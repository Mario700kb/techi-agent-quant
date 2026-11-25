"""Strategy Factory Phase D: the immutable campaign snapshot, program-wide DSR accounting, the
atomic recording of a campaign's results and the frozen ranking (operator authorization of
2026-11-24).

* **Snapshot** (``take_snapshot``): taken once, after the freeze and before any evaluation. It holds
  everything an evaluation needs and may depend on: the frozen candidates (specifications, hashes,
  inherited evidence rows), the dataset, broker, cost profile, costs and time-zone rule, the
  engine commit, the gates and the scenario matrix, the benchmark seeds, the split boundaries,
  the budget and the AI provenance, the historical trial count, the planned trial count and the
  **predetermined DSR basis** N = historical + planned. Recorded as the campaign event
  ``snapshot`` (unique), with its canonical sha256.
* **DSR** (``dsr_with_basis``): every candidate of a campaign is deflated against the SAME basis
  N (fixed in the snapshot, never reduced after results) and the variance of every available
  trial Sharpe (prior + all evaluated runs of the campaign): execution order cannot change a
  candidate's G4.
* **Recording** (``record_campaign``): one bundle from the offline runner, recorded in ONE
  transaction after every check; every frozen candidate must be accounted for (evaluated,
  abandoned or rejected); interrupted or partial bundles are refused.
* **Ranking**: only candidates whose six gate runs all pass, by criteria frozen in the snapshot;
  otherwise the result says NO QUALIFIED CANDIDATES. No new campaign is started.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    FactoryCampaign,
    FactoryCandidate,
    FactoryCandidateEvent,
    FactoryGenerationRun,
    FactoryStrategyVersion,
    FactoryTrial,
)
from maq_api.factory import campaign as campaigns
from maq_api.factory import evidence, generator, lifecycle, research
from maq_api.factory.spec import load
from maq_markets.backtest.metrics import expected_max_sharpe

BENCHMARK_SEEDS = 200  # protocol.BENCHMARK_SEEDS (pinned by a test on the engine branch)
GATES = {"min_expectancy": 0.0, "benchmark_percentile": 0.95, "max_drawdown": 0.10, "min_dsr": 0.95,
         "min_oos_trades": 100}  # protocol.GATES (pinned by a test)  # fmt: skip
RANKING = ("only candidates whose six gate runs all pass; lexicographic: highest minimum campaign DSR, "
           "highest worst-case OOS expectancy, lowest worst-case OOS max drawdown, highest minimum profit "
           "factor, highest minimum benchmark margin (OOS net - p95), lowest dispersion of OOS net across "
           "gate runs, highest share of positive OOS months, highest minimum OOS trade count; never by "
           "maximum profit alone")  # fmt: skip
CATEGORY_TO_NAME = {"indicators": "indicators", "dataset_bid_basis": "bid_basis", "broker_timezone": "timezone",
                    "broker_costs": "costs", "cost_profile": "spread_profile"}  # fmt: skip
NAME_TO_KIND = {"indicators": "evidence_indicators", "bid_basis": "evidence_bid_basis",
                "timezone": "evidence_timezone", "costs": "evidence_broker_costs",
                "spread_profile": "evidence_spread_profile"}  # fmt: skip


class CampaignRunError(ValueError):
    pass


def configurations(spec: dict[str, Any]) -> int:
    """Runs one trial evaluates: execution-spread scenarios x slippage scenarios (backtest.plan)."""
    costs = spec.get("costs") or {}
    es = costs.get("execution_spread") or {}
    return len(es.get("scenarios") or []) * len(costs.get("slippage_scenarios") or [0.0])


def _event(session: Session, campaign_id: int, event: str) -> FactoryCandidateEvent | None:
    return session.scalars(select(FactoryCandidateEvent).where(
        FactoryCandidateEvent.campaign_id == campaign_id, FactoryCandidateEvent.candidate_id.is_(None),
        FactoryCandidateEvent.event == event)).first()  # fmt: skip


def program_history(
    session: Session, program: str, exclude_campaign: int | None = None
) -> dict[str, Any]:
    """D-D2, never reduced: the recorded runs of the program's hand-written versions plus, for every
    campaign with a snapshot, its PLANNED configurations (an abandoned candidate still counts); and the
    recorded OOS Sharpes (for the variance). v03.4.7: summed over the program's FAMILY (cumulative across
    timeframes, ``campaign.PROGRAM_FAMILIES``): an M15/H1 program starts at the M5 program's N, and an M5
    program counts the M15/H1 runs once they exist. Unchanged while no other member has records."""
    family, members = campaigns.program_family(program)
    ids = campaigns.family_versions(session, program)
    rows = [t for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND)
                                       .order_by(FactoryTrial.id)) if t.strategy_version_id in ids]  # fmt: skip
    sharpes = [
        float(r["out_of_sample"]["daily_sharpe"])
        for t in rows
        for r in (t.result or {}).get("runs", [])
    ]
    handwritten = sum(len((t.result or {}).get("runs", [])) for t in rows
                      if not (t.settings or {}).get("campaign"))  # fmt: skip
    planned = 0
    for c in session.scalars(select(FactoryCampaign).where(FactoryCampaign.program.in_(members))):
        if c.id == exclude_campaign:
            continue
        snap = _event(session, c.id, "snapshot")
        if snap is not None:
            planned += int(snap.details["snapshot"]["planned_trial_count"])
    return {"historical_trial_count": handwritten + planned, "handwritten_runs": handwritten,
            "earlier_campaigns_planned": planned, "prior_sharpes": sharpes,
            "family": family, "members": list(members)}  # fmt: skip


def dsr_accounting(session: Session, program: str) -> dict[str, Any]:
    """v03.4.7: the DSR basis a NEW campaign of ``program`` would start from (before any of its trials):
    the family's historical count; for the planned maximum add ``max_candidates x 15``."""
    h = program_history(session, program)
    return {"program": program, "family": h["family"], "members": h["members"],
            "method": campaigns.TRIAL_COUNT_FAMILY if len(h["members"]) > 1 else campaigns.TRIAL_COUNT_PROGRAM,
            "historical_trial_count": h["historical_trial_count"], "handwritten_runs": h["handwritten_runs"],
            "earlier_campaigns_planned": h["earlier_campaigns_planned"],
            "prior_sharpes": len(h["prior_sharpes"]), "limitations": list(campaigns.FAMILY_LIMITATIONS)}  # fmt: skip


# --------------------------------------------------------------------------- snapshot
def take_snapshot(
    session: Session, campaign_name: str, engine_commit: str, actor: str | None
) -> dict[str, Any]:
    camp = campaigns.get(session, campaign_name)
    if camp.preregistration.get("research_snapshot") and generator.incompatible_calls(
        session, camp
    ):
        raise CampaignRunError(
            "a market-research campaign has calls made without the market generator/context: no snapshot"
        )
    if not lifecycle.frozen(session, camp.id):
        raise CampaignRunError("the campaign must be frozen before its snapshot")
    if _event(session, camp.id, "snapshot") is not None:
        raise CampaignRunError("the campaign already has its snapshot (immutable)")
    if len(engine_commit.strip()) < 7:
        raise CampaignRunError("name the engine commit that will evaluate the campaign")
    pre = camp.preregistration
    frozen = _event(session, camp.id, "frozen")
    assert frozen is not None
    template = session.get(FactoryStrategyVersion, camp.template_version_id)
    assert template is not None
    from maq_api.factory.dynamic_registry import _template_rows

    sources = _template_rows(session, camp)
    profile, costs, tz = (
        sources["evidence_spread_profile"],
        sources["evidence_broker_costs"],
        sources["evidence_timezone"],
    )
    if profile is None or costs is None or tz is None:
        raise CampaignRunError(
            "the template's cost profile, costs or time-zone evidence is missing"
        )
    swap = (costs.result or {}).get("swap") or {}
    candidates = []
    for entry in frozen.details["candidates"]:
        cand = session.get(FactoryCandidate, entry["id"])
        version = session.get(FactoryStrategyVersion, entry["version_id"])
        assert cand is not None and version is not None
        inherited = {}
        for row in session.scalars(select(FactoryTrial).where(FactoryTrial.strategy_version_id == version.id,
                                                              FactoryTrial.kind == "evidence_inherited")):  # fmt: skip
            name = CATEGORY_TO_NAME.get(str((row.settings or {}).get("category")))
            if name:
                inherited[name] = {"row": row.id, "row_hash": row.row_hash, "verdict": row.verdict}
        status = evidence.status(session, version.id, camp.server)
        candidates.append({"candidate_id": cand.id, "strategy_id": version.strategy_id, "version_id": version.id,
                           "spec_sha256": cand.spec_sha256, "rule_fingerprint": cand.rule_fingerprint, "spec": version.spec,
                           "configurations": configurations(version.spec), "inherited_evidence": inherited,
                           "backtest_ready": status["backtest_ready"], "open": status["open"],
                           "research": {k: (cand.research or {}).get(k) for k in
                                        ("family", "hypothesis", "evidence_refs", "model", "provider",
                                         "generation_run", "context_sha256", "prompt_sha256")}})  # fmt: skip
    gens = list(session.scalars(select(FactoryGenerationRun).where(FactoryGenerationRun.campaign_id == camp.id)
                                .order_by(FactoryGenerationRun.id)))  # fmt: skip
    # v03.4.1: the research sources every generation call actually saw, checked against the policy
    policy = research.ai_research_policy(camp)
    sent = sorted({str(r) for g in gens for r in ((g.details or {}).get("refs") or [])})
    ai_refs = [r for r in sent if r.startswith("ai:")]
    ai_in_context = [g.id for g in gens if "ai_research" in ((g.details or {}).get("context") or {})
                     or "ai_research_excluded" in ((g.details or {}).get("context") or {})]  # fmt: skip
    if policy == "excluded" and (ai_refs or ai_in_context):
        raise CampaignRunError("the pre-registration excludes AI research, but a generation context holds "
                               f"AI research (runs {ai_in_context or 'with ai refs'}): no snapshot")  # fmt: skip
    market = pre.get("research_snapshot")
    if market and generator.incompatible_calls(session, camp):
        raise CampaignRunError(
            "a market-research campaign has calls made without the market generator/context: no snapshot"
        )
    if market and any(r.startswith("tr:") for r in sent):
        raise CampaignRunError(
            "a market-research campaign saw exploratory trials with out-of-sample metrics: no snapshot"
        )
    research_sources = {
        "ai_research": policy,
        **({"market_research": {"sha256": market["sha256"], "row": market.get("row"),
                                "refs": [r for r in sent if r.startswith("mr:")],
                                "trial_lessons": [r for r in sent if r.startswith("tl:")]}} if market else {}),
        "dataset_statistics": [r for r in sent if r.startswith("ds:")],
        "exploratory_trials": [r for r in sent if r.startswith("tr:")],
        "ai_research_refs": ai_refs,
        "generation_contexts": [{"generation_run": g.id, "context_sha256": (g.details or {}).get("context_sha256"),
                                 "refs": len((g.details or {}).get("refs") or []),
                                 "generator_version": (g.details or {}).get("generator_version", "techi-generator/1"),
                                 "schema_sha256": (g.details or {}).get("schema_sha256"),
                                 "system_prompt_sha256": (g.details or {}).get("system_prompt_sha256"),
                                 "prompt_sha256": (g.details or {}).get("prompt_sha256"),
                                 "structured_output": bool((g.details or {}).get("structured_output"))}
                                for g in gens if g.kind == "reserved"],
        "generator_change": (lambda ev: None if ev is None else {"event": ev.id, **ev.details})(
            _event(session, camp.id, "generator_change")),
    }  # fmt: skip
    history = program_history(session, camp.program, exclude_campaign=camp.id)
    planned = sum(c["configurations"] for c in candidates)
    tpl_spec = load(template.spec)
    es = tpl_spec.costs.execution_spread
    ctx = pre["research_context"]
    snapshot = {
        "format": "techi-campaign-snapshot/1",
        "campaign": {"id": camp.id, "name": camp.name, "program": camp.program,
                     "preregistration_sha256": camp.preregistration_sha256, "frozen_event": frozen.id},
        "engine_commit": engine_commit.strip(), "taken_at": datetime.now(UTC).isoformat(), "taken_by": actor,
        "broker": {"server": camp.server, "account_type": pre["account_type"]},
        "instrument": pre["instrument"], "dataset_sha256": camp.dataset_id, "rule": tz.settings.get("rule"),
        "split": {"holdout_from_utc": ctx["holdout_from_utc"], "holdout_to_utc": ctx["holdout_to_utc"],
                  "last_bar_used_utc": ctx["last_bar_used_utc"], "bars_before_holdout": ctx["bars_used"],
                  "protocol": "in-sample = first 2/3 of the bars before the hold-out; out-of-sample = the rest; hold-out never evaluated"},
        "cost_profile": {"row": profile.id, "row_hash": profile.row_hash,
                         "profile_sha256": (profile.result or {}).get("profile_sha256"),
                         "profile": (profile.result or {}).get("profile")},
        "costs": {"row": costs.id, "row_hash": costs.row_hash,
                  "commission_per_lot_round_trip": float((costs.settings or {}).get("commission_per_lot_round_trip", 0.0)),
                  "swap_long": float(swap.get("swap_long", 0.0)), "swap_short": float(swap.get("swap_short", 0.0))},
        "timezone": {"row": tz.id, "row_hash": tz.row_hash},
        "gates": GATES, "gate_scenarios": list(es.gate_scenarios or []) if es else [],
        "scenario_matrix": {"execution_spread": [s.name for s in es.scenarios] if es else [],
                            "slippage": list(tpl_spec.costs.slippage_scenarios or [0.0]),
                            "decisive": "gate scenarios x non-zero slippage; the rest diagnostic"},
        "benchmark_seeds": {"first": 0, "count": BENCHMARK_SEEDS},
        "budget": {**pre["budget"], **{k: v for k, v in campaigns.budget_state(session, camp).items() if k != "pending_reservations"}},
        "ai_provenance": [{"id": g.id, "kind": g.kind, "provider": g.provider, "model": g.model, "cost_usd": g.cost_usd,
                           "context_sha256": (g.details or {}).get("context_sha256"), "refs": (g.details or {}).get("refs"),
                           "response_sha256": (g.details or {}).get("response_sha256"), "usage": (g.details or {}).get("usage")}
                          for g in gens],
        "research_sources": research_sources,
        "candidates": candidates,
        "historical_trial_count": history["historical_trial_count"],
        "planned_trial_count": planned,
        "dsr_basis_n": history["historical_trial_count"] + planned,
        "prior_sharpes": history["prior_sharpes"],
        "ranking_criteria": RANKING,
    }  # fmt: skip
    if pre.get(
        "dsr_accounting"
    ):  # v03.4.7: the family method names its members (M5 snapshots unchanged)
        snapshot["dsr_accounting"] = {"method": pre["dsr_accounting"]["method"], "family": history["family"],
                                      "members": history["members"],
                                      "limitations": pre["dsr_accounting"]["limitations"]}  # fmt: skip
    sha = campaigns.canonical_sha(snapshot)
    snap_row = FactoryCandidateEvent(campaign_id=camp.id, candidate_id=None, event="snapshot", actor=actor,
                                     details={"sha256": sha, "snapshot": snapshot})  # fmt: skip
    try:
        with session.begin_nested():
            session.add(snap_row)
            session.flush()
    except IntegrityError:
        raise CampaignRunError("a concurrent snapshot of this campaign exists") from None
    return {"campaign": camp.name, "sha256": sha, "dsr_basis_n": snapshot["dsr_basis_n"],
            "historical_trial_count": snapshot["historical_trial_count"], "planned_trial_count": planned,
            "candidates": len(candidates), "ready": sum(1 for c in candidates if c["backtest_ready"])}  # fmt: skip


def snapshot_of(session: Session, campaign_name: str) -> dict[str, Any]:
    camp = campaigns.get(session, campaign_name)
    ev = _event(session, camp.id, "snapshot")
    if ev is None:
        raise CampaignRunError("the campaign has no snapshot yet")
    if campaigns.canonical_sha(ev.details["snapshot"]) != ev.details["sha256"]:
        raise CampaignRunError("the stored snapshot does not hash to its recorded sha256")
    return {"sha256": ev.details["sha256"], "snapshot": ev.details["snapshot"]}


# --------------------------------------------------------------------------- DSR with a fixed basis
def dsr_with_basis(sharpe: float, days: int, skew: float, kurtosis: float, n_basis: int,
                   sharpes: list[float]) -> float:  # fmt: skip
    """Deflated Sharpe probability (Bailey & Lopez de Prado) with the selection bar of ``n_basis``
    trials (fixed before the results) and the variance of every available trial Sharpe."""
    if n_basis < len(sharpes):
        raise CampaignRunError(
            f"the DSR basis {n_basis} is smaller than the {len(sharpes)} evaluated configurations"
        )
    variance = statistics.variance(sharpes) if len(sharpes) > 1 else 0.0
    bar = expected_max_sharpe(n_basis, variance)
    denom = 1 - skew * sharpe + (kurtosis - 1) / 4 * sharpe * sharpe
    if denom <= 0 or days < 2:
        return 0.0
    return statistics.NormalDist().cdf((sharpe - bar) * math.sqrt(days - 1) / math.sqrt(denom))


def _verdict(gates: dict[str, bool]) -> str:
    return "INCONCLUSIVE" if not gates["G5_trades"] else ("PASS" if all(gates.values()) else "FAIL")


def _campaign_dsr(trial: dict[str, Any], n_basis: int, sharpes: list[float]) -> dict[str, Any]:
    runs = []
    for r in trial["runs"]:
        o = r["out_of_sample"]
        dsr = dsr_with_basis(
            float(o["daily_sharpe"]),
            int(o["days"]),
            float(o["skew"]),
            float(o["kurtosis"]),
            n_basis,
            sharpes,
        )
        gates = {**r["gates"], "G4_dsr": dsr >= GATES["min_dsr"]}
        runs.append({"scenario": r["scenario"], "slippage": r["slippage"], "gate": bool(r.get("gate")),
                     "recorded_dsr": r.get("dsr"), "recorded_n": r.get("trial_count"), "dsr": round(dsr, 12),
                     "G4_dsr": gates["G4_dsr"], "gates": gates, "verdict": _verdict(gates)})  # fmt: skip
    gated = [r for r in runs if r["gate"]]
    verdict = ("INCONCLUSIVE" if any(r["verdict"] == "INCONCLUSIVE" for r in gated)
               else "PASS" if gated and all(r["verdict"] == "PASS" for r in gated) else "FAIL")  # fmt: skip
    return {"method": "campaign basis: N fixed in the snapshot (historical + planned), variance of every "
                      "available trial Sharpe (prior + all evaluated runs of the campaign)",
            "n": n_basis, "variance_from": len(sharpes), "min_dsr": GATES["min_dsr"], "runs": runs,
            "trial_verdict": verdict}  # fmt: skip


# --------------------------------------------------------------------------- ranking
def ranking_key(trial: dict[str, Any], dsr: dict[str, Any]) -> tuple[float, ...]:
    gate = [r for r in trial["runs"] if r.get("gate")]
    oos = [r["out_of_sample"] for r in gate]
    dsr_gate = [r["dsr"] for r in dsr["runs"] if r["gate"]]
    nets = [float(o.get("net") or 0) for o in oos]
    margins = [
        float(o.get("net") or 0) - float((r.get("benchmark") or {}).get("p95") or 0)
        for o, r in zip(oos, gate, strict=True)
    ]
    months = [v for o in oos for v in ((o.get("series") or {}).get("monthly_net") or {}).values()]
    pos_share = (sum(1 for v in months if v > 0) / len(months)) if months else 0.0
    return (min(dsr_gate), min(float(o.get("expectancy") or -1e9) for o in oos),
            -max(float(o.get("max_drawdown") or 1) for o in oos),
            min(float(o.get("profit_factor") or 0) for o in oos), min(margins),
            -(statistics.pstdev(nets) if len(nets) > 1 else 0.0), pos_share,
            min(float(o.get("trades") or 0) for o in oos))  # fmt: skip


# --------------------------------------------------------------------------- recording
def _check_candidate_trial(
    session: Session, snap: dict[str, Any], entry: dict[str, Any], cand: dict[str, Any]
) -> list[str]:
    t = entry.get("trial") or {}
    problems = [f"missing {k}" for k in evidence.TRIAL_KEYS if k not in t]
    if problems:
        return problems
    vid = cand["version_id"]
    for ok, why in (
        (t["version_id"] == t["spec_sha256"] == vid, "the trial is not of the candidate's version"),
        (load(cand["spec"]).version_id() == vid, "the snapshot's candidate specification does not hash to its version"),
        (t["dataset"] == snap["dataset_sha256"], "another dataset than the snapshot's"),
        (t["server"] == snap["broker"]["server"], "another broker server than the snapshot's"),
        (t["profile_sha256"] == snap["cost_profile"]["profile_sha256"], "another cost profile than the snapshot's"),
        (t["rule"] == snap["rule"], "another time-zone rule than the snapshot's"),
        (str(t["code_commit"]) == snap["engine_commit"], "another engine commit than the snapshot's"),
        ((t.get("inputs") or {}).get("snapshot_sha256") == entry["_snapshot_sha"], "another campaign snapshot"),
        (str(t["holdout"]).startswith("not evaluated"), "a backtest trial never contains the hold-out"),
        (len(t["runs"]) == cand["configurations"], "the trial does not hold every planned configuration"),
    ):  # fmt: skip
        if not ok:
            problems.append(why)
    for i, r in enumerate(t["runs"], 1):
        if sorted(r.get("gates") or {}) != sorted(evidence.GATE_KEYS) or r.get(
            "verdict"
        ) != _verdict(r.get("gates") or {}):
            problems.append(f"run {i}: its verdict does not follow its gates")
        oos = r.get("out_of_sample") or {}
        if not all(
            isinstance(oos.get(k), int | float)
            for k in ("daily_sharpe", "days", "skew", "kurtosis")
        ):
            problems.append(f"run {i}: no out-of-sample daily Sharpe, days, skew or kurtosis")
    # inherited evidence: each named row must be this candidate's, INHERITED, unchanged and still current
    used = (t.get("inputs") or {}).get("evidence_trials") or {}
    sources = {}
    camp = session.get(FactoryCampaign, snap["campaign"]["id"])
    assert camp is not None
    from maq_api.factory.dynamic_registry import _template_rows

    current = _template_rows(session, camp)
    for name, kind in NAME_TO_KIND.items():
        row = session.get(FactoryTrial, used.get(name)) if isinstance(used.get(name), int) else None
        if row is None or row.kind != "evidence_inherited" or row.strategy_version_id != vid:
            problems.append(f"evidence {name}: not an inherited row of the candidate")
            continue
        st = row.settings or {}
        src = session.get(FactoryTrial, st.get("source_row")) if st.get("source_row") else None
        if row.verdict != "INHERITED" or not all((st.get("checks") or {"none": False}).values()):
            problems.append(f"evidence {name}: inheritance REFUSED or incomplete")
        if st.get("candidate") != cand["candidate_id"] or st.get("source_kind") != kind:
            problems.append(f"evidence {name}: another candidate or kind")
        if src is None or (st.get("hashes") or {}).get("source_row_hash") != src.row_hash:
            problems.append(f"evidence {name}: the source row changed or is missing")
        if src is not None and current.get(kind) is not None and current[kind].id != src.id:  # type: ignore[union-attr]
            problems.append(f"evidence {name}: stale (the template has newer {kind} evidence)")
        if snap["candidates"] and cand["inherited_evidence"].get(name, {}).get("row") != (
            row.id if row else None
        ):
            problems.append(f"evidence {name}: not the row named in the snapshot")
        sources[name] = src
    if not evidence.status(session, vid, snap["broker"]["server"])["backtest_ready"]:
        problems.append("the candidate is not backtest-ready on the snapshot's server")
    return problems


def record_campaign(session: Session, campaign_name: str, raw: bytes, *, expected_sha256: str,
                    source: str, actor: str | None) -> dict[str, Any]:  # fmt: skip
    """Record one campaign's results atomically (call inside one transaction)."""
    sha = hashlib.sha256(raw).hexdigest()
    if sha != expected_sha256.strip().lower():
        raise CampaignRunError(f"the bundle's sha256 is {sha}, not the one named")
    try:
        bundle = json.loads(raw)
    except ValueError:
        raise CampaignRunError("the bundle is not JSON") from None
    camp = campaigns.get(session, campaign_name)
    if _event(session, camp.id, "results") is not None:
        raise CampaignRunError("the campaign's results are already recorded")
    if generator.incompatible_calls(session, camp):  # SEC-01 re-check (v03.4.6, review LOW-1)
        raise CampaignRunError(
            "a market-research campaign has calls made without the market generator/context: "
            "no results are recorded"
        )
    stored = snapshot_of(session, campaign_name)
    snap, snap_sha = stored["snapshot"], stored["sha256"]
    problems: list[str] = []
    if bundle.get("format") != "techi-campaign-results/1" or bundle.get("campaign") != camp.name:
        problems.append("not a results bundle of this campaign")
    if bundle.get("snapshot_sha256") != snap_sha:
        problems.append("the bundle was produced from another snapshot")
    if bundle.get("engine_commit") != snap["engine_commit"]:
        problems.append("the bundle's engine commit is not the snapshot's")
    entries = bundle.get("entries") or []
    by_id = {c["candidate_id"]: c for c in snap["candidates"]}
    seen = [e.get("candidate_id") for e in entries]
    if sorted(seen) != sorted(by_id) or len(set(seen)) != len(seen):
        problems.append(
            f"the bundle must account for every frozen candidate exactly once ({sorted(by_id)})"
        )
    for e in entries:
        e["_snapshot_sha"] = snap_sha
        cand = by_id.get(e.get("candidate_id"))
        if cand is None:
            continue
        status = e.get("status")
        if status == "evaluated":
            problems += [
                f"candidate {cand['candidate_id']}: {p}"
                for p in _check_candidate_trial(session, snap, e, cand)
            ]
            raw_t = json.dumps(e.get("trial"), indent=1, sort_keys=True, default=str).encode()
            if hashlib.sha256(raw_t).hexdigest() != e.get("trial_sha256"):
                problems.append(
                    f"candidate {cand['candidate_id']}: the trial does not hash to its trial_sha256"
                )
        elif status in ("abandoned", "rejected"):
            if not str(e.get("reason") or "").strip():
                problems.append(f"candidate {cand['candidate_id']}: {status} without a reason")
            if status == "rejected" and cand["backtest_ready"]:
                problems.append(
                    f"candidate {cand['candidate_id']}: rejected although backtest-ready"
                )
        else:
            problems.append(
                f"candidate {cand['candidate_id']}: status {status!r} (interrupted or unknown) cannot be recorded"
            )
    if problems:
        raise CampaignRunError("; ".join(problems[:12]))
    evaluated = [e for e in entries if e["status"] == "evaluated"]
    for e in evaluated:  # duplicates: the same file or the same evaluation recorded already
        fp = evidence.runs_fingerprint(e["trial"])
        for old in session.scalars(
            select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND)
        ):
            if (old.settings or {}).get("trial_sha256") == e["trial_sha256"] or (
                old.settings or {}
            ).get("runs_fingerprint") == fp:
                raise CampaignRunError(
                    f"candidate {e['candidate_id']}: this evaluation is already recorded (row {old.id})"
                )
    chain = evidence.verify_chain(session)
    if not chain["ok"]:
        raise CampaignRunError(
            f"the factory_trials chain is broken at row {chain['first_bad']}: nothing recorded"
        )
    sharpes = [
        *snap["prior_sharpes"],
        *(float(r["out_of_sample"]["daily_sharpe"]) for e in evaluated for r in e["trial"]["runs"]),
    ]
    n_basis = int(snap["dsr_basis_n"])
    results, ranked = [], []
    for e in entries:
        cand = by_id[e["candidate_id"]]
        cand_row = session.get(FactoryCandidate, cand["candidate_id"])
        assert cand_row is not None
        if e["status"] != "evaluated":
            lifecycle.transition(
                session,
                cand_row,
                "abandoned",
                actor,
                {"status": e["status"], "reason": e["reason"]},
            )
            results.append({"candidate_id": cand["candidate_id"], "strategy_id": cand["strategy_id"], "status": e["status"],
                            "reason": e["reason"], "verdict": None})  # fmt: skip
            continue
        trial = e["trial"]
        dsr = _campaign_dsr(trial, n_basis, sharpes)
        settings = {"trial_sha256": e["trial_sha256"], "runs_fingerprint": evidence.runs_fingerprint(trial),
                    "server": trial["server"], "snapshot_sha256": snap_sha, "code_commit": trial["code_commit"],
                    "profile_sha256": trial["profile_sha256"], "rule": trial["rule"], "split": trial["split"],
                    "runs": len(trial["runs"]), "campaign": camp.name, "candidate": cand["candidate_id"],
                    "dsr_basis": f"campaign basis N = {n_basis}", "dsr_evidence": dsr, "recorded_verdict": trial["verdict"],
                    "operator_approval": bundle.get("operator_approval"), "source": evidence._source(source, "campaign results"),
                    "recorded_by": actor, **evidence.derived_settings(trial)}  # fmt: skip
        row = evidence.append_trial(session, version_id=cand["version_id"], dataset_id=trial["dataset"],
                                    kind=evidence.BACKTEST_KIND, settings=settings, result=trial,
                                    verdict=dsr["trial_verdict"])  # fmt: skip
        lifecycle.transition(
            session,
            cand_row,
            "backtested",
            actor,
            {"trial_row": row.id, "verdict": dsr["trial_verdict"]},
        )
        item = {"candidate_id": cand["candidate_id"], "strategy_id": cand["strategy_id"], "status": "evaluated",
                "trial_row": row.id, "verdict": dsr["trial_verdict"], "recorded_verdict": trial["verdict"]}  # fmt: skip
        results.append(item)
        if dsr["trial_verdict"] == "PASS":
            ranked.append((ranking_key(trial, dsr), item))
    ranked.sort(key=lambda x: x[0], reverse=True)
    ranking = [{"rank": i + 1, **item, "key": list(key)} for i, (key, item) in enumerate(ranked)]
    summary = {"bundle_sha256": sha, "snapshot_sha256": snap_sha, "dsr_basis_n": n_basis, "results": results,
               "ranking": ranking, "label": "QUALIFIED CANDIDATES" if ranking else "NO QUALIFIED CANDIDATES",
               "verdicts": {v: sum(1 for r in results if r.get("verdict") == v) for v in ("PASS", "FAIL", "INCONCLUSIVE")},
               "not_evaluated": sum(1 for r in results if r["status"] != "evaluated"), "ranking_criteria": snap["ranking_criteria"]}  # fmt: skip
    ev = FactoryCandidateEvent(
        campaign_id=camp.id, candidate_id=None, event="results", actor=actor, details=summary
    )
    try:
        with session.begin_nested():
            session.add(ev)
            session.flush()
    except IntegrityError:
        raise CampaignRunError("a concurrent recording of this campaign's results exists") from None
    return summary
