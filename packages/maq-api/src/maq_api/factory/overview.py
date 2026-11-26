"""Strategy Factory dashboard data (read-only): every value comes from a recorded row.

Three statuses per version are kept apart and never merged:

* ``readiness``: is the version backtest-ready (per broker server, from the recorded evidence)?
* ``outcome``: the verdict of its latest recorded backtest trial (or none);
* ``lifecycle``: the v03.5.0 lifecycle state (``factory.lifecycle``: derived from the evidence plus the
  recorded operator transitions);
* ``eligibility``: may it be promoted to trading? Today always NOT ELIGIBLE: promotion needs a
  passing backtest, a one-time hold-out, forward PAPER and an operator approval, and none of
  those steps exists yet. A recorded FAIL makes the reason explicit.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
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
from maq_api.factory import evidence, lifecycle, market_research, research

GATE_KEYS = ("G1_expectancy", "G2_benchmark", "G3_drawdown", "G4_dsr", "G5_trades")


def _gate_matrix(t: FactoryTrial) -> list[dict[str, Any]]:
    corrected = {
        (r["scenario"], r["slippage"]): r
        for r in (t.settings or {}).get("dsr_evidence", {}).get("runs", [])
    }
    out = []
    for r in (t.result or {}).get("runs", []):
        if not r.get("gate"):
            continue
        oos = r.get("out_of_sample") or {}
        fix = corrected.get((r["scenario"], r["slippage"]), {})
        out.append({"scenario": r["scenario"], "slippage": r["slippage"], "verdict": r.get("verdict"),
                    "gates": {k: bool((r.get("gates") or {}).get(k)) for k in GATE_KEYS},
                    "values": {"expectancy": oos.get("expectancy"), "net": oos.get("net"),
                               "benchmark_p95": (r.get("benchmark") or {}).get("p95"),
                               "benchmark_median": (r.get("benchmark") or {}).get("median"),
                               "max_drawdown": oos.get("max_drawdown"), "trades": oos.get("trades"),
                               "dsr_recorded": r.get("dsr"), "dsr_corrected": fix.get("dsr")}})  # fmt: skip
    return out


def _backtest(t: FactoryTrial, versions: dict[str, FactoryStrategyVersion]) -> dict[str, Any]:
    v = versions.get(t.strategy_version_id)
    ev = (t.settings or {}).get("dsr_evidence") or {}
    runs = (t.result or {}).get("runs") or []
    series = [{"scenario": r["scenario"], "slippage": r["slippage"],
               "in_sample": (r.get("in_sample") or {}).get("series"),
               "out_of_sample": (r.get("out_of_sample") or {}).get("series")}
              for r in runs if r.get("gate") and (r.get("out_of_sample") or {}).get("series")]  # fmt: skip
    return {"row": t.id, "version_id": t.strategy_version_id, "strategy_id": v.strategy_id if v else None,
            "version": v.version_label if v else None, "verdict": t.verdict, "created_at": t.created_at.isoformat(),
            "server": (t.settings or {}).get("server"), "trial_sha256": (t.settings or {}).get("trial_sha256"),
            "runs": len(runs), "gate_runs": sum(1 for r in runs if r.get("gate")),
            "dsr_basis": (t.settings or {}).get("dsr_basis"), "corrected_dsr_n": ev.get("n"),
            "corrected_dsr_max": max((r["dsr"] for r in ev.get("runs", [])), default=None),
            "corrected_verdict": ev.get("trial_verdict"), "gate_matrix": _gate_matrix(t),
            "series": series, "split": (t.result or {}).get("split"),
            "campaign": (t.settings or {}).get("campaign"), "candidate": (t.settings or {}).get("candidate"),
            "snapshot_sha256": (t.settings or {}).get("snapshot_sha256"),
            "recorded_verdict": (t.settings or {}).get("recorded_verdict")}  # fmt: skip


def _artifact(t: FactoryTrial) -> dict[str, Any]:
    runs = (t.result or {}).get("runs") or []
    monthly = [{"scenario": r.get("scenario"), "slippage": r.get("slippage"),
                "in_sample": (r.get("in_sample") or {}).get("monthly_net_usd"),
                "out_of_sample": (r.get("out_of_sample") or {}).get("monthly_net_usd"),
                "oos_summary": {k: (r.get("out_of_sample") or {}).get(k) for k in
                                ("net_usd", "max_dd_pct", "win_rate_pct", "profit_factor", "sharpe_annual",
                                 "sortino_annual", "spread_cost_usd", "slippage_cost_usd", "swap_usd",
                                 "commission_usd", "trades")}}
               for r in runs if r.get("gate")]  # fmt: skip
    return {"row": t.id, "kind": t.kind, "version_id": t.strategy_version_id,
            "bound_trial_row": (t.settings or {}).get("trial_row"), "label": (t.settings or {}).get("label"),
            "verified_digests": (t.settings or {}).get("verified_digests"), "created_at": t.created_at.isoformat(),
            "gate_runs": monthly}  # fmt: skip


def _market_research(t: FactoryTrial) -> dict[str, Any]:
    """v03.4.4 (R-6): a recorded in-sample market-research snapshot, its identity re-verified on read."""
    snap = t.result or {}
    digest = (t.settings or {}).get("snapshot_sha256")
    return {"row": t.id, "row_hash": t.row_hash, "sha256": digest, "verified": market_research.sha256(snap) == digest,
            "created_at": t.created_at.isoformat(), "recorded_by": (t.settings or {}).get("recorded_by"),
            "format": snap.get("format"), "window": snap.get("window"), "source": snap.get("source"),
            "sections": snap.get("sections"), "limitations": snap.get("limitations")}  # fmt: skip


def _campaign_event(session: Session, campaign_id: int, event: str) -> FactoryCandidateEvent | None:
    return session.scalars(select(FactoryCandidateEvent).where(
        FactoryCandidateEvent.campaign_id == campaign_id, FactoryCandidateEvent.candidate_id.is_(None),
        FactoryCandidateEvent.event == event)).first()  # fmt: skip


def _snapshot_view(session: Session, campaign_id: int) -> dict[str, Any] | None:
    ev = _campaign_event(session, campaign_id, "snapshot")
    if ev is None:
        return None
    snap = ev.details["snapshot"]
    return {"sha256": ev.details["sha256"], "taken_at": snap["taken_at"], "engine_commit": snap["engine_commit"],
            "dsr_basis_n": snap["dsr_basis_n"], "historical_trial_count": snap["historical_trial_count"],
            "planned_trial_count": snap["planned_trial_count"], "candidates": len(snap["candidates"]),
            "ranking_criteria": snap["ranking_criteria"], "dataset_sha256": snap["dataset_sha256"],
            "cost_profile_sha256": snap["cost_profile"]["profile_sha256"], "broker": snap["broker"],
            "research_sources": snap.get("research_sources")}  # fmt: skip


def _generator_view(session: Session, campaign_id: int) -> dict[str, Any]:
    """Which generator contract each call used, and the recorded change (v03.4.2)."""
    calls = [{"reservation": g.id, "version": (g.details or {}).get("generator_version", "techi-generator/1"),
              "structured_output": bool((g.details or {}).get("structured_output"))}
             for g in session.scalars(select(FactoryGenerationRun).where(FactoryGenerationRun.campaign_id == campaign_id,
                                                                        FactoryGenerationRun.kind == "reserved")
                                      .order_by(FactoryGenerationRun.id))]  # fmt: skip
    ev = _campaign_event(session, campaign_id, "generator_change")
    change = None if ev is None else {"from": ev.details.get("from"), "to": ev.details.get("to"),
                                      "reason": ev.details.get("reason"), "at": ev.created_at.isoformat()}  # fmt: skip
    return {"calls": calls, "change": change}


def _research_model_view(session: Session, c: FactoryCampaign) -> dict[str, Any]:
    """v03.4.9 (read-only): the pre-registered research model, effort, request settings and budget, and per
    reserved call the exact request sha256 it paid for (profile campaigns), its cost and the served model.
    Campaigns without a ``model_profile`` (campaign-1/2/3) show the default model at the API default effort,
    priced with the registry's frozen legacy basis."""
    pre = c.preregistration or {}
    profile = pre.get("model_profile") or {}
    req, price = profile.get("request") or {}, profile.get("pricing") or {}
    budget = pre.get("budget") or {}
    override = budget.get("operator_override")
    runs = list(session.scalars(select(FactoryGenerationRun).where(FactoryGenerationRun.campaign_id == c.id)
                                .order_by(FactoryGenerationRun.id)))  # fmt: skip
    outcomes = {r.reservation_id: r for r in runs if r.kind in ("completed", "failed")}
    calls = []
    for r in (x for x in runs if x.kind == "reserved"):
        out = outcomes.get(r.id)
        od = (out.details or {}) if out is not None else {}
        usage = ((od.get("meta") or {}).get("usage_details")) or {}
        calls.append({"reservation": r.id, "request_sha256": ((r.details or {}).get("model_request") or {}).get("request_sha256"),
                      "estimate_usd": r.cost_usd, "cost_usd": out.cost_usd if out is not None else None,
                      "outcome": out.kind if out is not None else "pending",
                      "response_model": out.model if out is not None else None,
                      "model_mismatch": bool((od.get("model_check") or {}).get("mismatch")),
                      "thinking_tokens": usage.get("thinking_tokens"), "output_tokens": usage.get("output_tokens")})  # fmt: skip
    return {"model": pre.get("model"), "effort": pre.get("effort"), "profile": bool(profile),
            "effective_effort": req.get("effective_effort"), "api_default_effort": req.get("api_default_effort"),
            "transport": req.get("transport") or "messages.create",
            "max_output_tokens": budget.get("max_output_tokens"), "max_usd": budget.get("max_usd"),
            "max_calls": budget.get("max_calls"), "max_candidates": budget.get("max_candidates"),
            "budget_override": None if not override else {"max_usd": override.get("max_usd"),
                                                          "max_output_tokens": override.get("max_output_tokens"),
                                                          "reason": override.get("reason")},
            "pricing": {"input_per_mtok": price.get("input_per_mtok"), "output_per_mtok": price.get("output_per_mtok"),
                        "source": price.get("source"), "verified_on": price.get("verified_on")} if price else None,
            "requires_30_day_retention": req.get("requires_30_day_retention"), "calls": calls}  # fmt: skip


def _results_view(session: Session, campaign_id: int) -> dict[str, Any] | None:
    ev = _campaign_event(session, campaign_id, "results")
    return None if ev is None else {**ev.details, "recorded_at": ev.created_at.isoformat()}


def _eligibility(outcome: str | None, row: int | None) -> dict[str, Any]:
    if outcome == "FAIL":
        reason = f"backtest FAIL (trial row {row}): rejected for promotion"
    elif outcome == "INCONCLUSIVE":
        reason = f"backtest INCONCLUSIVE (trial row {row})"
    elif outcome == "PASS":
        reason = "hold-out, forward PAPER and operator approval not done"
    else:
        reason = "no backtest recorded"
    return {"eligible": False, "label": "NOT ELIGIBLE", "reason": reason}


def build(session: Session) -> dict[str, Any]:
    from maq_api.factory import manager  # manager reads this module's trial views

    versions = {
        v.id: v
        for v in session.scalars(
            select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at)
        )
    }
    trials = list(session.scalars(select(FactoryTrial).order_by(FactoryTrial.id)))
    backtests = [t for t in trials if t.kind == evidence.BACKTEST_KIND]
    latest: dict[str, FactoryTrial] = {}
    for t in backtests:
        latest[t.strategy_version_id] = t
    # v03.4.5 (read-only): the campaign a generated version came from (its accepted candidate's hash).
    campaign_names = {c.id: c.name for c in session.scalars(select(FactoryCampaign))}
    source_campaign = {
        sha: campaign_names.get(cid)
        for sha, cid in session.execute(
            select(FactoryCandidate.spec_sha256, FactoryCandidate.campaign_id).where(
                FactoryCandidate.spec_sha256.is_not(None)
            )
        )
    }
    status_rows = []
    for v in versions.values():
        try:
            st = evidence.status(session, v.id)
            readiness = {s: d["backtest_ready"] for s, d in st["by_server"].items()}
        except evidence.EvidenceError:  # a version in a newer format than this build
            readiness = {}
        last_trial = latest.get(v.id)
        outcome = last_trial.verdict if last_trial else None
        status_rows.append({"version_id": v.id, "strategy_id": v.strategy_id, "version": v.version_label,
                            "status": v.status, "source": "generated" if (v.source_file or "").startswith("generated:") else "bundled",
                            "instrument": v.instrument, "timeframe": v.timeframe, "campaign": source_campaign.get(v.id),
                            "readiness": {"label": "BACKTEST READY" if any(readiness.values()) else "NOT READY",
                                          "by_server": readiness},
                            "outcome": {"label": outcome or "NO BACKTEST", "trial_row": last_trial.id if last_trial else None},
                            "eligibility": _eligibility(outcome, last_trial.id if last_trial else None),
                            "lifecycle": lifecycle.version_state(session, v.id).state})  # fmt: skip
    camps = []
    for c in session.scalars(select(FactoryCampaign).order_by(FactoryCampaign.id)):
        cs = session.scalars(
            select(FactoryCandidate).where(FactoryCandidate.campaign_id == c.id)
        ).all()
        camps.append({"name": c.name, "program": c.program, "server": c.server, "created_at": c.created_at.isoformat(),
                      "preregistration_sha256": c.preregistration_sha256, "model": c.preregistration.get("model"),
                      "template_version_id": c.template_version_id, "budget": campaigns.budget_state(session, c),
                      "candidates": {"accepted": sum(1 for x in cs if x.status == "accepted"),
                                     "refused": sum(1 for x in cs if x.status == "refused")},
                      "prior_runs_at_creation": c.preregistration.get("prior_runs_at_creation"),
                      "ai_research": c.preregistration.get("ai_research"),
                      "generator": _generator_view(session, c.id),
                      "research_model": _research_model_view(session, c),
                      "ai_research_effective": research.ai_research_policy(c),
                      "lifecycle": lifecycle.summary(session, c.id),
                      "snapshot": _snapshot_view(session, c.id), "results": _results_view(session, c.id)})  # fmt: skip

    def _evidence_of(spec_sha: str | None) -> dict[str, str]:
        rows = [
            t
            for t in trials
            if t.strategy_version_id == spec_sha and t.kind == "evidence_inherited"
        ]
        return {str((t.settings or {}).get("category")): t.verdict for t in rows}

    def _proposed(x: FactoryCandidate, key: str) -> Any:
        """A refused proposal's own text (v03.4.2 keeps the raw proposal): untrusted, cleaned, short."""
        raw = (x.research or {}).get("proposal")
        value = raw.get(key) if isinstance(raw, dict) else None
        return research.clean(value, 300) if isinstance(value, str) else None

    candidates = [{"id": x.id, "campaign_id": x.campaign_id, "status": x.status, "strategy_id": x.strategy_id,
                   "lifecycle": lifecycle.state(session, x.id),
                   "version_id": x.spec_sha256 if x.spec_sha256 in versions else None,
                   "evidence": _evidence_of(x.spec_sha256),
                   "family": (x.research or {}).get("family") or _proposed(x, "family"),
                   "hypothesis": (x.research or {}).get("hypothesis") or _proposed(x, "hypothesis"),
                   "generator_version": (x.research or {}).get("generator_version"),
                   "evidence_refs": (x.research or {}).get("evidence_refs"), "model": (x.research or {}).get("model"),
                   "context_sha256": (x.research or {}).get("context_sha256"),
                   "regime_assumptions": (x.research or {}).get("regime_assumptions"),
                   "known_limitations": (x.research or {}).get("known_limitations"),
                   "spec_sha256": x.spec_sha256, "problems": x.problems, "created_at": x.created_at.isoformat()}
                  for x in session.scalars(select(FactoryCandidate).order_by(FactoryCandidate.id.desc()).limit(200))]  # fmt: skip
    activity: list[dict[str, Any]] = [
        {"at": t.created_at.isoformat(), "what": f"{t.kind} {t.verdict}", "ref": f"trial row {t.id}",
         "hash": t.row_hash[:16]} for t in trials[-40:]]  # fmt: skip
    activity += [{"at": e.created_at.isoformat(), "what": f"candidate {e.event}" if e.candidate_id else f"campaign {e.event}", "ref": f"candidate {e.candidate_id}" if e.candidate_id else f"campaign {e.campaign_id}", "hash": None}
                 for e in session.scalars(select(FactoryCandidateEvent).order_by(FactoryCandidateEvent.id.desc()).limit(40))]  # fmt: skip
    activity += [{"at": g.created_at.isoformat(), "what": f"generation {g.kind} ({g.model}, {g.cost_usd:.4f} USD)", "ref": f"campaign {g.campaign_id}", "hash": None}
                 for g in session.scalars(select(FactoryGenerationRun).order_by(FactoryGenerationRun.id.desc()).limit(40))]  # fmt: skip
    activity.sort(key=lambda a: a["at"], reverse=True)
    profiles = [{"row": t.id, "server": (t.settings or {}).get("server"), "account_type": (t.settings or {}).get("account_type"),
                 "verdict": t.verdict, "representativeness": (t.settings or {}).get("representativeness"),
                 "profile_sha256": (t.result or {}).get("profile_sha256"), "overall": (t.result or {}).get("overall"),
                 "markup": (t.result or {}).get("markup"), "created_at": t.created_at.isoformat()}
                for t in trials if t.kind == "evidence_spread_profile"]  # fmt: skip
    programs = sorted({v.strategy_id.split("-C")[0] for v in versions.values()})
    return {"versions": status_rows, "backtests": [_backtest(t, versions) for t in reversed(backtests)],
            "artifacts": [_artifact(t) for t in trials if t.kind == evidence.ANALYSIS_KIND],
            "market_research": [_market_research(t) for t in reversed(trials) if t.kind == market_research.KIND],
            "campaigns": camps, "candidates": candidates, "activity": activity[:60], "cost_profiles": profiles,
            "accounting": [{**campaigns.program_accounting(session, p), "family": campaigns.program_family(p)[0]}
                           for p in programs],
            "counters": manager.counters(session),
            "chain": evidence.verify_chain(session)}  # fmt: skip
