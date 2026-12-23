"""v03.22.0 (U2.3 / U4.3): the research program overview and the XAUUSD data-governance view. READ ONLY.

Derived on read from the authoritative records (trial ledger, G4-C ledger, campaigns, factor studies, the span
registers, the registered datasets): nothing is stored, nothing is classified here, no market observation is read.
The overview keeps every evidence stage apart so that a positive backtest is never read as a qualified strategy.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

FORMAT: Final = "techi-program-overview/1"
DATA_FORMAT: Final = "techi-data-governance/1"
#: the evidence stages, in order; each is a different claim and none implies the next
STAGES: Final = (
    ("technical_success", "the execution ran to the end (no financial meaning)"),
    (
        "positive_backtest",
        "a development backtest with a positive net (in-sample; no statistical meaning)",
    ),
    ("statistical_acceptance", "G2 benchmark and the G4 DSR at the cumulative N_sel"),
    ("robustness_acceptance", "the robustness stage on another registered development dataset"),
    ("protected_validation", "one look at an independent validation span (V); none so far"),
    ("formal_paper_eligibility", "operator approval through the promotion chain after every gate"),
    ("trading_authorization", "a separate operator decision; DEMO/REAL locked in code"),
)
PERMITTED: Final = {
    "D": "development research (exploration, generation, backtests)",
    "U": "unclassified: no research use until classified by the operator",
    "C": "veto only (previously exposed: contaminated for selection)",
    "V": "independent validation only (protected; one sealed look; never exploration)",
    "H": "protected hold-out: never read by research",
    "E": "consumed confirmatory span: burned for every later claim",
}


def program_summary(session: Session, *, global_ledger: Mapping[str, Any] | None) -> dict[str, Any]:
    from maq_api.db.models import FactoryStrategyVersion, ResearchJob
    from maq_api.research import campaigns
    from maq_api.research import confirmatory as g4c
    from maq_api.research import factor_studies as fs

    rows = campaigns.listing(session)
    stages = Counter(
        str(r.get("qualification_stage")) for r in rows if r.get("qualification_stage")
    )
    led = g4c.ledger(session)
    claims = g4c.claims(session)
    studies = fs.studies(session)
    jobs = dict(
        session.execute(select(ResearchJob.state, func.count()).group_by(ResearchJob.state)).all()
    )
    versions = int(session.scalar(select(func.count()).select_from(FactoryStrategyVersion)) or 0)
    gl = dict(global_ledger or {})
    comps = dict(gl.get("components") or {})
    return {
        "format": FORMAT, "at": datetime.now(UTC).isoformat(),
        "campaigns": {"total": len(rows), "by_status": dict(Counter(r["status"] for r in rows)),
                      "by_mode": dict(Counter(str(r.get("research_mode") or r.get("mode")) for r in rows)),
                      "by_outcome": dict(Counter(str(r.get("outcome")) for r in rows if r.get("outcome"))),
                      "qualification_stages": dict(stages)},
        "strategy_versions": versions,
        "ledger": {"status": gl.get("status"), "n_sel": gl.get("n_sel"), "n_raw": gl.get("n_raw"),
                   "components": {k: comps.get(k) for k in ("evolution_screened_hypotheses", "research_trials",
                                                            "factory_runs", "factor_looks", "confirmatory_looks")}},
        "confirmatory": {"n_conf": led["n_conf"], "alpha_spent": led["alpha_spent"],
                         "lifetime_alpha": led["lifetime_alpha"], "alpha_left": round(led["lifetime_alpha"] - led["alpha_spent"], 10),
                         "claims": [{"key": c["key"], "status": c["status"], "verdict": c.get("verdict"),
                                     "family": c.get("family")} for c in claims],
                         "binding_active": led["binding_active"]},
        "factor_studies": {"total": len(studies), "by_status": dict(Counter(s.get("status") for s in studies)),
                           "budget": fs.budget(session)},
        "jobs": {k: int(v) for k, v in jobs.items()},
        "qualified_strategies": int(stages.get("qualified", 0)),
        "failed_hypotheses": {"confirmatory": sum(1 for c in claims if c.get("verdict") == "fail"),
                              "campaigns_without_candidate": int(Counter(r.get("outcome") for r in rows).get(campaigns.NO_CANDIDATE, 0))},
        "budgets": {"campaign_ai_ceiling_usd": campaigns.CAMPAIGN_MAX_AI_USD,
                    "fs1_looks_left": fs.budget(session)["left"],
                    "confirmatory_alpha_left": round(led["lifetime_alpha"] - led["alpha_spent"], 10)},
        "stages": [{"id": s, "meaning": m} for s, m in STAGES],
        "notice": "A positive backtest is not a qualified strategy: qualification needs every stage above.",
    }  # fmt: skip


def data_governance(session: Session) -> dict[str, Any]:
    """Every XAUUSD span with its class, provider, coverage, exposure and permitted use (registers only)."""
    from maq_api.research import confirmatory as g4c
    from maq_api.research import confirmatory_spans as cs
    from maq_api.research import spans

    reg = spans.register()
    burned = g4c.ledger(session)["burned_windows"]
    out = []
    for s in reg["spans"]:
        provider = "HistData (tick bid/ask)" if "histdata" in s["id"] else ("IC Markets MT5 bars" if "factory" in s["id"]
                                                                           else "any provider")  # fmt: skip
        out.append({"id": s["id"], "class": s["span_class"], "label": s["label"], "start": s["start"], "end": s["end"],
                    "status": s["status"], "provider": provider, "permitted_use": PERMITTED.get(s["span_class"]),
                    "exposure": s["status"], "source": s.get("source")})  # fmt: skip
    for s in cs.register()["spans"]:
        consumed = [b for b in burned if b["start"] < s["end"] and s["start"] < b["end"]]
        out.append({"id": s["id"], "class": "E", "label": "confirmatory span E", "start": s["start"], "end": s["end"],
                    "status": "consumed" if consumed else s["status"], "provider": "HistData (tick bid/ask)",
                    "permitted_use": "development only (OD-DATA-4)" if cs.released()
                    else PERMITTED["E"] if consumed else "one pre-registered G4-C look",
                    "exposure": f"consumed by {', '.join(b['claim'] for b in consumed)}" if consumed else "unexposed",
                    "source": s.get("decision")})  # fmt: skip
    emb = cs.register()["embargo"]
    out.append({"id": "xauusd-confirmatory-embargo", "class": "U", "label": "embargo (E -> D)", "start": emb["start"],
                "end": emb["end"], "status": "embargo", "provider": "-", "permitted_use": "none (embargo)",
                "exposure": "embargo", "source": "techi-confirm-span/1"})  # fmt: skip
    out.sort(key=lambda r: r["start"])
    exclusions = reg.get("validation_exclusions") or []
    return {"format": DATA_FORMAT, "spans": out, "validation_exclusions": exclusions,
            "span_register_sha256": reg["sha256"], "confirm_register_sha256": cs.REGISTER_SHA256,
            "remaining_confirmatory": "none freely available: E is consumed; V is reserved for the independent "
                                      "validation of a qualified candidate; H is protected; only future observations "
                                      "collected prospectively after a pre-registration can be new independent data",
            "notice": "Classification changes only by a reviewed register commit; another provider of the same period "
                      "is the same exposure, never an independent sample."}  # fmt: skip
