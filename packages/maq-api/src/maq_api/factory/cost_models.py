"""Strategy Factory cost models: the verified IC Standard profile (read only) and a separately versioned
IC Raw cost model (``techi-cost-profile/2``, v03.5 research laboratory; local, not deployed).

Two kinds, never mixed:

* ``techi-cost-profile/1`` (Standard) is a READ-ONLY VIEW of what is already recorded: the latest PASS
  ``evidence_spread_profile`` of the template and server (C-16 modeled = the exported tick history + the
  MEASURED Standard markup, 0.10 on ICMarketsSC-Demo) and the latest ``evidence_broker_costs`` (C-18). Nothing
  is recomputed, re-labelled or written; its identity stays the recorded ``profile_sha256``.
* ``techi-cost-profile/2`` (Raw) is a NEW declarative document built from recorded data only:
  - spread: the BASE history profile stored inside the Standard row (``base_profile``; the tick export
    ``52947c81...`` on production). The IC C-16 review (2026-11-24) found the history to be Raw-level (Standard
    live = history + 0.10 measured); no live quote of a Raw account was ever measured, so the spread is
    UNVERIFIED for a Raw account. It is applied to the whole history as an assumption: there is no historical
    Raw execution cost and none is invented;
  - commission: IC public pricing, Raw MT5 USD 3.50 per lot per side (7.00 round turn), "public price, not
    yet verified on an account statement";
  - slippage, swap, rollover, session costs and contract specification: copied from the template, the
    server's MT5 export header and the recorded time-zone rule, each labelled verified or unverified.

  Every assumption carries ``status`` (verified / unverified) and its source. The document's identity is the
  SHA-256 of its canonical JSON (no runtime timestamp). It is recorded as evidence (kind
  ``evidence_cost_model``, never a backtest run: N unchanged; it covers no C-requirement, so readiness is
  unchanged) only by the host command ``maq-api factory raw-cost-model --execute --approve-sha256 <sha>``
  (dry run by default). No previous backtest, profile or evidence row is ever changed.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryDataset, FactoryTrial
from maq_api.factory import evidence

STANDARD_FORMAT = "techi-cost-profile/1"
RAW_FORMAT = "techi-cost-profile/2"
STANDARD_KIND = "ic_standard_modeled"
RAW_KIND = "ic_raw_modeled"
KIND = "evidence_cost_model"  # a factory_trials kind (String(32)); never a backtest, never counted in N
VERDICT = "RECORDED"
VERIFIED, UNVERIFIED = "verified", "unverified"
# IC public pricing (Raw Trading Ltd, FSA SD018), read 2026-11-24 (work/ic-evidence review, section 5, sources
# 1-2): Raw MetaTrader "$3.5" per lot per side, "$7.0 per lot round turn". NOT seen on an account statement.
RAW_COMMISSION_PER_LOT_SIDE_USD = 3.50
RAW_COMMISSION_ROUND_TURN_USD = 7.00
RAW_COMMISSION_SOURCE = (
    "IC public pricing (ic.com/global/en/trading-pricing/spreads and trading-accounts/overview, read 2026-11-24): "
    "Raw MT5 USD 3.50 per lot per side, 7.00 round turn"
)
RAW_COMMISSION_STATUS_NOTE = "public price, not yet verified on an account statement"
LABEL = "modeled_execution_spread_calibrated_2026-11"


class CostModelError(ValueError):
    pass


def sha256(doc: dict[str, Any]) -> str:
    """The identity of a cost-model document: sha256 of its canonical (stored) JSON."""
    body = json.dumps(evidence.canonical(doc), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _latest(session: Session, version_id: str, kind: str, server: str, verdicts: tuple[str, ...]) -> FactoryTrial | None:  # fmt: skip
    rows = session.scalars(select(FactoryTrial).where(
        FactoryTrial.strategy_version_id == version_id, FactoryTrial.kind == kind)
        .order_by(FactoryTrial.id.desc()))  # fmt: skip
    return next(
        (r for r in rows if r.verdict in verdicts and evidence.trial_server(session, r) == server),
        None,
    )


def _export_meta(
    session: Session, server: str, instrument: str
) -> tuple[FactoryDataset | None, dict[str, Any]]:
    """The latest registered MT5 export of the server and symbol (its header: swap and contract spec)."""
    for d in session.scalars(select(FactoryDataset).order_by(FactoryDataset.registered_at.desc())):
        if evidence.dataset_server(d) == server and d.instrument == instrument:
            return d, dict((d.quality or {}).get("meta") or {})
    return None, {}


def _num(value: Any) -> Any:
    try:
        return float(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return value


def standard_view(session: Session, version_id: str, server: str) -> dict[str, Any] | None:
    """``techi-cost-profile/1``: the recorded Standard profile and costs of (template, server), read only.
    None when no PASS profile of the server is recorded. Never recomputes or rewrites anything."""
    row = evidence.latest_spread_profile(session, version_id, server)
    if row is None:
        return None
    res, st = row.result or {}, row.settings or {}
    costs = _latest(session, version_id, "evidence_broker_costs", server, ("RECORDED",))
    markup = res.get("markup") or {}
    commission = (costs.settings or {}).get("commission_per_lot_round_trip") if costs else None
    return {
        "format": STANDARD_FORMAT, "kind": STANDARD_KIND, "server": server, "account_type": st.get("account_type"),
        "template_version_id": version_id, "verified": True,
        "spread": {"profile_sha256": res.get("profile_sha256"), "base_profile_sha256": res.get("base_profile_sha256"),
                   "tick_file_sha256": res.get("sha256"), "markup_spread_adjust": markup.get("spread_adjust"),
                   "overall": res.get("overall"),
            "hours": (res.get("profile") or {}).get("hours"),
            "windows": (res.get("profile") or {}).get("windows"), "row": row.id, "row_hash": row.row_hash, "verdict": row.verdict,
                   "representativeness": st.get("representativeness"), "status": VERIFIED,
                   "source": "evidence_spread_profile (C-16 PASS)"},
        "commission": {"round_turn_usd": commission, "status": VERIFIED if costs else UNVERIFIED,
                       "row": costs.id if costs else None,
                       "source": (costs.settings or {}).get("source") if costs else None},
        "swap": ((costs.result or {}).get("swap") if costs else None),
        "unverified_assumptions": [] if costs else ["commission"],
    }  # fmt: skip


def build_raw(session: Session, version_id: str, server: str) -> dict[str, Any]:
    """The ``techi-cost-profile/2`` Raw document of a server, from recorded data only (read only)."""
    tpl = evidence._version(session, version_id)
    spec = evidence._spec(tpl)
    es = spec.costs.execution_spread
    if es is None:
        raise CostModelError(
            "the template has no costs.execution_spread (a v0.3+ template is needed)"
        )
    std = evidence.latest_spread_profile(session, version_id, server)
    if std is None:
        raise CostModelError(f"no PASS Standard spread profile of {server!r} for this template")
    res = std.result or {}
    base, base_sha = res.get("base_profile"), res.get("base_profile_sha256")
    adjust = float((res.get("markup") or {}).get("spread_adjust") or 0.0)
    if not isinstance(base, dict) or not base_sha or adjust <= 0:
        # without a measured positive Standard markup the history IS the Standard price: nothing says it is
        # Raw-level, so no Raw spread can be derived (never invented)
        raise CostModelError("the Standard profile carries no measured markup over a base history profile: "
                             "no Raw-level spread can be derived")  # fmt: skip
    dataset, meta = _export_meta(session, server, tpl.instrument)
    tz = _latest(session, version_id, "evidence_timezone", server, ("RECORDED",))
    slippage = list(spec.costs.slippage_scenarios or [])
    contract = {k: _num(meta.get(k)) if k not in ("symbol", "currency_profit") else meta.get(k)
                for k in ("symbol", "digits", "point", "contract_size", "tick_size", "tick_value", "volume_min",
                          "volume_step", "volume_max", "currency_profit")}  # fmt: skip
    swap = {k: meta.get(k) for k in ("swap_mode", "swap_long", "swap_short", "swap_rollover3days")}
    windows = base.get("windows") or {}
    assumptions = [
        {"id": "spread", "status": UNVERIFIED,
         "statement": "Raw-level spread = the exported tick history (the Standard profile's base, before the measured "
                      f"Standard markup of {adjust:.2f}); never measured on live quotes of a Raw account",
         "source": f"evidence_spread_profile row {std.id} base_profile_sha256 {base_sha}"},
        {"id": "spread_history", "status": UNVERIFIED,
         "statement": "a November 2026 profile applied to the whole history as an assumption; no historical Raw "
                      "execution cost exists", "source": LABEL},
        {"id": "commission", "status": UNVERIFIED,
         "statement": f"USD {RAW_COMMISSION_PER_LOT_SIDE_USD:.2f} per lot per side ({RAW_COMMISSION_ROUND_TURN_USD:.2f} "
                      f"round turn): {RAW_COMMISSION_STATUS_NOTE}", "source": RAW_COMMISSION_SOURCE},
        {"id": "slippage", "status": UNVERIFIED,
         "statement": "the template's adverse slippage scenarios per fill, the same as Standard; never measured on a Raw "
                      "account", "source": "template costs.slippage_scenarios"},
        {"id": "swap", "status": UNVERIFIED,
         "statement": "the swap of the server's MT5 export header (same symbol), exported from the account that "
                      "produced the export; not verified for a Raw account; the current rate applied retroactively",
         "source": f"dataset {dataset.id if dataset else None}"},
        {"id": "rollover_timing", "status": VERIFIED if tz is not None else UNVERIFIED,
         "statement": "swap charged at server midnight by the recorded time-zone rule; the daily break and the "
                      "window minutes measured from the tick history",
         "source": f"evidence_timezone row {tz.id if tz else None}"},
        {"id": "session_costs", "status": UNVERIFIED,
         "statement": "per server hour and rollover window spread statistics of the base history profile",
         "source": f"base_profile_sha256 {base_sha}"},
        {"id": "contract", "status": UNVERIFIED,
         "statement": "contract size, tick size/value and volume limits of the server's MT5 export header; assumed "
                      "equal on a Raw account (same server and symbol), not verified on one",
         "source": f"dataset {dataset.id if dataset else None}"},
        {"id": "margin", "status": UNVERIFIED, "statement": "not modeled here (C-18 margin pending)",
         "source": "IC C-16/C-18 review 2026-11-24, section 6"},
    ]  # fmt: skip
    return {
        "format": RAW_FORMAT, "kind": RAW_KIND, "instrument": tpl.instrument, "server": server,
        "account_type": "raw", "template_version_id": version_id, "label": LABEL,
        "spread": {"model": "broker_account_profile", "profile": base, "profile_sha256": base_sha,
                   "tick_file_sha256": res.get("sha256"), "derived_from_row": std.id,
                   "derived_from_row_hash": std.row_hash, "standard_profile_sha256": res.get("profile_sha256"),
                   "standard_markup_spread_adjust": adjust,
                   "scenarios": [{"name": "profile_base", "rule": "bucket_p50"},
                                 {"name": "profile_stress", "rule": "bucket_p95"}],
                   "gate_scenarios": None, "gate_scenarios_note": "operator decision pending (no Raw gate scenarios)",
                   "status": UNVERIFIED},
        "commission": {"per_lot_per_side_usd": RAW_COMMISSION_PER_LOT_SIDE_USD,
                       "round_turn_usd": RAW_COMMISSION_ROUND_TURN_USD, "currency": "USD",
                       "source": RAW_COMMISSION_SOURCE, "status": UNVERIFIED, "note": RAW_COMMISSION_STATUS_NOTE},
        "slippage": {"scenarios_price_units": slippage, "per": "fill, adverse",
                     "exclude_zero_for_performance": bool(spec.costs.performance_scenarios_exclude_zero_slippage),
                     "status": UNVERIFIED},
        "swap": {**swap, "unit": "points per lot per night (swap_mode as exported)", "dataset": dataset.id if dataset else None,
                 "label": "current_rate_applied_retroactively", "status": UNVERIFIED},
        "rollover": {"daily_break": base.get("break"), "swap_time": "server_midnight_by_timezone_rule",
                     "timezone_rule": (tz.settings or {}).get("rule") if tz else None,
                     "timezone_row": tz.id if tz else None, "triple_swap_day": swap.get("swap_rollover3days"),
                     "pre_break_minutes": es.session_windows.pre_break_minutes,
                     "post_open_minutes": es.session_windows.post_open_minutes,
                     "status": VERIFIED if tz is not None else UNVERIFIED},
        "session_costs": {"clock": base.get("clock"), "by_server_hour": base.get("hours"), "windows": windows,
                          "missing_hours": base.get("missing_hours"), "status": UNVERIFIED},
        "contract": {**contract, "dataset": dataset.id if dataset else None, "status": UNVERIFIED},
        "assumptions": assumptions,
        "unverified_assumptions": [a["id"] for a in assumptions if a["status"] == UNVERIFIED],
        "historical_raw_execution_costs": "none: no Raw account execution was ever recorded",
    }  # fmt: skip


def find(session: Session, digest: str) -> FactoryTrial | None:
    return next((t for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == KIND))
                 if (t.settings or {}).get("sha256") == digest), None)  # fmt: skip


def load_verified(session: Session, digest: str) -> tuple[FactoryTrial, dict[str, Any]]:
    """The recorded Raw cost model, after recomputing its identity from the stored content."""
    row = find(session, digest)
    if row is None:
        raise CostModelError(
            f"no recorded cost model {digest[:12]} (record it with the host command first)"
        )
    if row.verdict != VERDICT or sha256(row.result or {}) != digest:
        raise CostModelError("the recorded cost model does not match its sha256")
    return row, dict(row.result or {})


def recorded(session: Session) -> list[dict[str, Any]]:
    """Every recorded cost model (read only)."""
    out = []
    for t in session.scalars(
        select(FactoryTrial).where(FactoryTrial.kind == KIND).order_by(FactoryTrial.id)
    ):
        r = t.result or {}
        out.append({"row": t.id, "row_hash": t.row_hash, "sha256": (t.settings or {}).get("sha256"),
                    "format": r.get("format"), "kind": r.get("kind"), "server": r.get("server"),
                    "account_type": r.get("account_type"), "unverified_assumptions": r.get("unverified_assumptions"),
                    "intact": sha256(r) == (t.settings or {}).get("sha256"),
                    "created_at": t.created_at.isoformat(), "operator": (t.settings or {}).get("operator")})  # fmt: skip
    return out


def record(
    session: Session, doc: dict[str, Any], *, approve_sha256: str | None, operator: str | None
) -> FactoryTrial:
    """Append the Raw cost model once, ONLY with the operator's approval of its exact sha256."""
    digest = sha256(doc)
    if approve_sha256 != digest:
        raise CostModelError(f"the operator approves the exact document: --approve-sha256 {digest}")
    if doc.get("format") != RAW_FORMAT or doc.get("kind") != RAW_KIND:
        raise CostModelError(f"only a {RAW_FORMAT} {RAW_KIND} document is recorded here")
    if find(session, digest) is not None:
        raise CostModelError(f"this cost model is already recorded ({digest[:12]})")
    chain = evidence.verify_chain(session)
    if not chain["ok"]:
        raise CostModelError(
            f"the factory_trials chain is broken at row {chain['first_bad']}: nothing recorded"
        )
    return evidence.append_trial(session, version_id=str(doc["template_version_id"]), dataset_id=None, kind=KIND,
                                 settings={"server": doc["server"], "account_type": doc["account_type"],
                                           "format": doc["format"], "sha256": digest, "operator": operator,
                                           "approved_sha256": approve_sha256},
                                 result=doc, verdict=VERDICT)  # fmt: skip
