"""Strategy Factory Phase B: the research evidence a generation may see (D-B2, 2026-11-24).

Three sources, each with a stable reference id the candidates must cite:

* ``ds:*``  dataset statistics computed on the Mac from bars BEFORE the hold-out only (stored in
  the campaign's pre-registration, checked there);
* ``tr:*``  exploratory results of recorded backtest trials of the program: in-sample and
  out-of-sample metrics and gates only (a backtest trial never contains the hold-out);
* ``ai:*``  persisted AI research (agent outputs of real analysis runs), ONLY when its provenance
  proves that every market datum it saw lies outside the protected hold-out window.

Eligibility of a research record is decided from the underlying market-data interval and source
provenance, never from the creation time alone. A record is excluded when:

* its run is simulated, failed, not of the campaign's instrument, or not from the MT5 gateway;
* its provenance lacks the market-data interval (first bar, last bar, quote time, snapshot time):
  provenance that cannot be established excludes the record;
* any part of that interval overlaps the hold-out window [holdout_from, holdout_to];
* the account state its snapshot carried is not provably independent of the hold-out (v03.4.1,
  fail closed; see ``account_state``): every MT5 analysis snapshot shows the PAPER account (balance,
  cumulative P&L, today's P&L, open positions and the statistics derived from them), so ONE PAPER
  trade that was active inside the hold-out window and known at the run excludes the whole record,
  whatever its text says; a snapshot taken before the PAPER account replaced the DEMO account in the
  snapshot (F17-B1) or without a snapshot time is excluded too, and an unreadable ledger excludes
  every record;
* its text matches an instruction-like pattern (prompt-injection protection, an extra guard only).

A campaign may also exclude persisted AI research altogether (pre-registration ``ai_research:
excluded``, the default): then no analysis, and nothing derived from one (not even the exclusion
counts), enters the generation context.

Kept text is limited to fixed fields, cleaned and truncated, and passed to the model as quoted JSON
data. Holdout runs or results are never read (only ``backtest`` trial rows are).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AnalysisRun,
    FactoryCampaign,
    FactoryTrial,
    SignalPaperTrade,
)
from maq_api.factory import campaign as campaigns
from maq_api.factory import evidence

MAX_AI_ITEMS = 40
# F17-B1 (deployed 2026-11-19 23:30 UTC) replaced the MT5 DEMO account in the analysis snapshot by the
# PAPER ledger. Before it the snapshot carried the DEMO account, whose history (the operator also
# trades it by hand) the system cannot examine: account-state independence cannot be established.
# The boundary is set conservatively after the deployment.
PAPER_ACCOUNT_SNAPSHOT_SINCE = datetime(2026, 11, 20, tzinfo=UTC)
AI_RESEARCH_POLICIES = ("excluded", "eligible_only")
MAX_TEXT = 600
INJECTION = re.compile(
    r"ignore (all|any|the|previous|prior)|disregard|system prompt|you are now|new instructions|"
    r"override|jailbreak|act as|<\s*/?\s*(system|instructions?)|risk_per_trade|max_daily_loss|"
    r"broker_writes|execute (the|this|an?) order",
    re.IGNORECASE,
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        out = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=UTC)


def clean(text: Any, limit: int = MAX_TEXT) -> str:
    """Data, not instructions: control characters and markup removed, whitespace collapsed,
    truncated (the model receives it inside a JSON string)."""
    out = _CONTROL.sub(" ", str(text or ""))
    out = out.replace("`", "'").replace("<", "(").replace(">", ")")
    out = " ".join(out.split())
    return out[:limit]


def interval(provenance: dict[str, Any]) -> tuple[datetime, datetime] | None:
    """The market-data interval a run saw: from its first bar to the later of its last bar, its
    quote and its snapshot time. None when any of them is missing (provenance not established)."""
    market = provenance.get("market_data") or {}
    if market.get("source") != "mt5-gateway":
        return None
    first = _ts(market.get("first_bar_time"))
    last = [_ts(market.get(k)) for k in ("last_bar_time", "quote_time", "snapshot_taken_at")]
    if first is None or any(x is None for x in last):
        return None
    return first, max(x for x in last if x is not None)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def account_state(run_at: datetime | None, holdout: tuple[datetime, datetime],
                  paper: list[SignalPaperTrade] | None) -> tuple[bool, str]:  # fmt: skip
    """Whether the account state an analysis snapshot carried is provably independent of the
    hold-out (fail closed: anything that cannot be established excludes the record).

    The snapshot shows the PAPER ledger: its balance and cumulative P&L contain every trade closed
    before the run, today's P&L the trades closed that day, and the positions the trades still open.
    A trade is part of that state when it was opened at or before the run; it carries hold-out
    information when its life up to the run touches the hold-out window."""
    if run_at is None:
        return False, "account-state provenance not established (no snapshot time)"
    if run_at < PAPER_ACCOUNT_SNAPSHOT_SINCE:
        return (
            False,
            "account-state provenance not established (DEMO account in the snapshot, before F17-B1)",
        )
    if paper is None:
        return False, "account-state provenance not established (PAPER ledger unreadable)"
    start, end = holdout
    for p in paper:
        opened, closed = _aware(p.opened_at), _aware(p.closed_at)
        if opened is None or opened > run_at:
            continue  # not yet part of the account the run saw
        known_until = run_at if closed is None else min(closed, run_at)
        if opened <= end and known_until >= start:
            return (
                False,
                "its snapshot's PAPER account includes trading activity in the hold-out window",
            )
    return True, "independent"


def eligible(run: AnalysisRun, holdout: tuple[datetime, datetime],
             paper: list[SignalPaperTrade] | None, instrument: str) -> tuple[bool, str]:  # fmt: skip
    """Whether a research run may be shown to the generator, and why not."""
    if run.simulated or run.status not in ("completed", "partial"):
        return False, "simulated or not completed"
    if (run.instrument or "") != instrument:
        return False, "another instrument"
    span = interval(run.provenance or {})
    if span is None:
        return False, "market-data provenance not established"
    start, end = holdout
    if span[0] <= end and span[1] >= start:
        return False, "its market data overlap the hold-out window"
    run_at = _ts((run.provenance or {}).get("market_data", {}).get("snapshot_taken_at"))
    ok, why = account_state(run_at, holdout, paper)
    if not ok:
        return False, why
    return True, "eligible"


def _ai_items(session: Session, camp: FactoryCampaign, holdout: tuple[datetime, datetime]) -> tuple[list[dict[str, Any]], dict[str, int]]:  # fmt: skip
    instrument = camp.preregistration["instrument"]
    # the snapshot of an MT5 run lists the MT5 PAPER ledger (open positions, daily statistics)
    paper: list[SignalPaperTrade] | None
    try:
        paper = list(
            session.scalars(select(SignalPaperTrade).where(SignalPaperTrade.engine == "mt5"))
        )
    except SQLAlchemyError:
        paper = None  # fail closed: every record is excluded below
    reasons: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    # every run (simulated ones are counted as excluded), newest market data first
    runs = session.scalars(
        select(AnalysisRun).order_by(AnalysisRun.started_at.desc(), AnalysisRun.id)
    )
    for run in runs:
        ok, why = eligible(run, holdout, paper, instrument)
        if not ok:
            reasons[why] = reasons.get(why, 0) + 1
            continue
        outputs = session.scalars(select(AgentOutput).where(AgentOutput.run_id == run.id, AgentOutput.status == "ok")
                                  .order_by(AgentOutput.id))  # fmt: skip
        for out in outputs:
            payload = out.payload or {}
            analysis = payload.get("analysis") or {}
            text = " ".join(
                str(x) for x in (analysis.get("setup"), payload.get("invalidation")) if x
            )
            if INJECTION.search(text) or INJECTION.search(str(out.rationale or "")):
                reasons["instruction-like text (prompt-injection guard)"] = (
                    reasons.get("instruction-like text (prompt-injection guard)", 0) + 1
                )
                continue
            span = interval(run.provenance or {})
            items.append({"ref": f"ai:{out.id}", "run": run.id, "agent": out.agent_id,
                          "data_interval_utc": [span[0].isoformat(), span[1].isoformat()] if span else None,
                          "action": out.action, "confidence": out.confidence, "regime": out.regime,
                          "basis": clean(analysis.get("basis"), 40), "setup": clean(analysis.get("setup")),
                          "invalidation": clean(payload.get("invalidation"), 300)})  # fmt: skip
            if len(items) >= MAX_AI_ITEMS:
                return items, reasons
    return items, reasons


def _trial_items(session: Session, camp: FactoryCampaign) -> list[dict[str, Any]]:
    ids = campaigns.program_versions(session, camp.program)
    out = []
    for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND)
                             .order_by(FactoryTrial.id)):  # fmt: skip
        if t.strategy_version_id not in ids:
            continue
        result = t.result or {}
        assert str(result.get("holdout", "")).startswith("not evaluated"), (
            "a backtest row never holds the hold-out"
        )
        runs = [{"scenario": r["scenario"], "slippage": r["slippage"], "gate": r["gate"],
                 "oos": {k: (r.get("out_of_sample") or {}).get(k) for k in ("net", "trades", "win_rate", "expectancy", "max_drawdown", "daily_sharpe")},
                 "in_sample_net": (r.get("in_sample") or {}).get("net"), "gates": r["gates"]}
                for r in result.get("runs", []) if r.get("gate")]  # fmt: skip
        out.append({"ref": f"tr:{t.id}", "version": t.strategy_version_id[:12], "verdict": t.verdict,
                    "split": result.get("split"), "gate_runs": runs,
                    "corrected_dsr_max": max((x["dsr"] for x in (t.settings or {}).get("dsr_evidence", {}).get("runs", [])), default=None)})  # fmt: skip
    return out


def build(session: Session, camp: FactoryCampaign) -> dict[str, Any]:
    """The research context of one generation call, bounded and hold-out-free, with its refs."""
    if camp.preregistration.get("research_snapshot"):
        return build_market(session, camp)
    ctx = camp.preregistration["research_context"]
    holdout = (_ts(ctx["holdout_from_utc"]), _ts(ctx["holdout_to_utc"]))
    assert holdout[0] is not None and holdout[1] is not None
    window = (holdout[0], holdout[1])
    stats = {f"ds:{k}": v for k, v in sorted(ctx["statistics"].items())}
    policy = ai_research_policy(camp)
    trials = _trial_items(session, camp)
    body: dict[str, Any] = {
        "format": "techi-generation-context/1", "campaign": camp.name,
        "instrument": camp.preregistration["instrument"], "server": camp.server,
        "protected_holdout_utc": [window[0].isoformat(), window[1].isoformat()],
        "research_sources": {"ai_research": policy},
        "dataset_statistics": {"bars_used": ctx["bars_used"], "last_bar_used_utc": ctx["last_bar_used_utc"],
                               "items": stats},
        "exploratory_trials": trials}  # fmt: skip
    ai: list[dict[str, Any]] = []
    if policy == "eligible_only":
        ai, excluded = _ai_items(session, camp, window)
        body["ai_research"] = ai
        body["ai_research_excluded"] = dict(sorted(excluded.items()))
    # policy "excluded": no analysis is read at all, and nothing derived from one is added
    refs = sorted([*stats, *(t["ref"] for t in trials), *(a["ref"] for a in ai)])
    return {"context": body, "refs": refs}


CONTEXT_MARGIN_BYTES = 512  # the frame around the market-research block (keys, braces)


def build_market(session: Session, camp: FactoryCampaign) -> dict[str, Any]:
    """v03.4.4 (R-4, D-R1/D-R2): the context of a campaign with a recorded market-research snapshot.

    Sources: the in-sample dataset statistics (``ds:*``, equal to the snapshot's, checked), the
    snapshot's sections (``mr:*``) and the in-sample trial diagnostics (``tl:*``). Nothing else: no
    exploratory trial with out-of-sample metrics (``tr:*``), no AI research, no account data. The
    sections enter whole, in a fixed priority order, while the context fits ``max_context_bytes``;
    omitted ones are listed."""
    from maq_api.factory import market_research as mr

    pre = camp.preregistration
    ref, ctx = pre["research_snapshot"], pre["research_context"]
    row, snap = mr.load_verified(session, ref["sha256"])
    if row.id != ref.get("row") or row.row_hash != ref.get("row_hash"):
        raise evidence.EvidenceError(
            "the research snapshot row differs from the one bound at pre-registration"
        )
    if (
        ctx.get("window") != "is_only"
        or ctx["statistics"] != snap["sections"]["dataset_statistics"]
    ):
        raise evidence.EvidenceError(
            "the research context statistics are not the snapshot's in-sample statistics"
        )
    if ai_research_policy(camp) != "excluded":
        raise evidence.EvidenceError("a market-research campaign keeps ai_research excluded")
    gen = pre.get("generator")
    # v03.4.10: techi-generator/5 reads exactly the techi-generator/4 research (the same builder, D-1); v03.9.5: /6 too
    if isinstance(gen, dict) and gen.get("version") in ("techi-generator/4", "techi-generator/5", "techi-generator/6",
                                                        "techi-generator/7", "techi-generator/8", "techi-generator/9"):  # fmt: skip
        return _build_mtf(session, camp, snap, gen)
    holdout = (_ts(ctx["holdout_from_utc"]), _ts(ctx["holdout_to_utc"]))
    assert holdout[0] is not None and holdout[1] is not None
    stats = {f"ds:{k}": v for k, v in sorted(ctx["statistics"].items())}
    body: dict[str, Any] = {
        "format": "techi-generation-context/2", "campaign": camp.name,
        "instrument": pre["instrument"], "server": camp.server,
        "protected_holdout_utc": [holdout[0].isoformat(), holdout[1].isoformat()],
        "research_sources": {"ai_research": "excluded", "market_research": ref["sha256"], "trial_lessons": "is_only",
                             "out_of_sample_results": "withheld"},
        "dataset_statistics": {"window": "is_only", "bars_used": ctx["statistics_bars"],
                               "last_bar_used_utc": ctx["statistics_last_bar_utc"], "items": stats},
        "market_research": {},
    }  # fmt: skip
    frame = len(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    budget = int(pre["budget"]["max_context_bytes"]) - frame - CONTEXT_MARGIN_BYTES
    block, omitted = mr.generator_view(snap, budget)
    body["market_research"] = block
    sections = block["sections"]
    refs = [*stats, *(f"mr:{k}" for k in sections if k != "trial_lessons")]
    if "trial_lessons" in sections:
        refs += [t["ref"] for t in sections["trial_lessons"]["trials"]]
    return {"context": body, "refs": sorted(refs), "omitted_sections": omitted}


def rendered_size(value: Any) -> int:
    """Bytes of ``value`` as the research prompt layout sends it (``ai_context.columnar_deep``)."""
    from maq_api.services.ai_context import columnar_deep

    return len(json.dumps(columnar_deep(value), sort_keys=True, separators=(",", ":")).encode())


def _build_mtf(
    session: Session, camp: FactoryCampaign, snap: dict[str, Any], gen: dict[str, Any]
) -> dict[str, Any]:
    """v03.4.7 (techi-generator/4, ``techi-generation-context/3``): the in-sample market research of a
    ``techi-market-research/2`` snapshot of the TEMPLATE timeframe, fail closed: another format, another
    timeframe, a derived snapshot for an M5 template or an M5 one for M15/H1 is refused (never a fallback to
    the legacy research). Compared with context/2 it states the timeframe and the bar basis and leaves out
    every hold-out boundary: no out-of-sample or hold-out number or time, no verdict, gate, AI research or
    account datum is part of it."""
    from maq_api.db.models import FactoryStrategyVersion
    from maq_api.factory import market_research as mr

    pre = camp.preregistration
    ctx = pre["research_context"]
    template = session.get(FactoryStrategyVersion, camp.template_version_id)
    timeframe = template.timeframe if template is not None else None
    if mr.research_format(snap) != 2:
        raise evidence.EvidenceError(
            "techi-generator/4 reads a techi-market-research/2 snapshot only"
        )
    if mr.snapshot_timeframe(snap) != timeframe or gen.get("timeframe") != timeframe:
        raise evidence.EvidenceError(
            "the research snapshot, the generator and the template differ in timeframe"
        )
    if mr.derived(snap) != (timeframe != "M5"):
        raise evidence.EvidenceError(
            "an M15/H1 template needs a derived snapshot, an M5 template the M5 one"
        )
    stats = {f"ds:{k}": v for k, v in sorted(ctx["statistics"].items())}
    body: dict[str, Any] = {
        "format": "techi-generation-context/3", "campaign": camp.name, "instrument": pre["instrument"],
        "server": camp.server, "timeframe": timeframe, "bar_minutes": gen["bar_minutes"],
        "bars_basis": gen["bars_basis"],
        "research_sources": {"ai_research": "excluded", "market_research": pre["research_snapshot"]["sha256"],
                             "trial_lessons": "is_only", "out_of_sample_results": "withheld",
                             "window": "in-sample only"},
        "dataset_statistics": {"window": "is_only", "bars_used": ctx["statistics_bars"],
                               "last_bar_used_utc": ctx["statistics_last_bar_utc"], "items": stats},
        "market_research": {},
    }  # fmt: skip
    frame = len(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    budget = int(pre["budget"]["max_context_bytes"]) - frame - CONTEXT_MARGIN_BYTES
    # techi-generator/9 measures what is sent (lossless tables): sections the raw JSON has no room for still fit
    rendered = gen.get("version") == "techi-generator/9"
    if rendered:
        budget = int(pre["budget"]["max_context_bytes"]) - rendered_size(body) - CONTEXT_MARGIN_BYTES
    block, omitted = mr.generator_view(snap, budget, rendered_size if rendered else None)
    body["market_research"] = block
    sections = block["sections"]
    refs = [*stats, *(f"mr:{k}" for k in sections if k != "trial_lessons")]
    if "trial_lessons" in sections:
        refs += [t["ref"] for t in sections["trial_lessons"]["trials"]]
    return {"context": body, "refs": sorted(refs), "omitted_sections": omitted}


def ai_research_policy(camp: FactoryCampaign) -> str:
    """The campaign's pre-registered AI-research policy. A pre-registration without one (written
    before v03.4.1) is treated as ``excluded`` (fail closed)."""
    value = camp.preregistration.get("ai_research", "excluded")
    return value if value in AI_RESEARCH_POLICIES else "excluded"


def residual_risks() -> list[str]:
    return [
        "Pretrained models know market history up to their training cutoff, possibly including the hold-out period: "
        "OOS and hold-out results of AI-generated candidates are not fully independent; forward PAPER is mandatory (D-E2).",
        "Eligible AI research was written by language models that may also carry that knowledge.",
        "Dataset statistics summarise pre-hold-out bars only, but the strategy family itself may be known to the model "
        "from public literature (selection by reputation is not measured by the gates).",
    ]


def holdout_window_days(camp: FactoryCampaign) -> float:
    ctx = camp.preregistration["research_context"]
    a, b = _ts(ctx["holdout_from_utc"]), _ts(ctx["holdout_to_utc"])
    return (b - a) / timedelta(days=1) if a and b else 0.0
