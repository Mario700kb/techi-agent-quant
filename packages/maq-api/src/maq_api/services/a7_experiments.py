"""A7 shadow experiment reports as versioned documents (``config_versions`` kind ``a7_experiment``).

A report is recorded by the host command ``maq-api a7 record-experiment`` (an operator as actor,
audited like every configuration version, immutable) and shown read-only by
``GET /ai-diagnostics/experiments``. Only metrics, ids and hashes are kept: no snapshot, no bar, no
price, no model rationale. Every report carries the restrictions it was produced under (never
independent validation, never prompt tuning, never learning).
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import Operator
from maq_api.permissions import Permission
from maq_api.services import config_versions as cv

KIND: Final = "a7_experiment"
HORIZONS: Final = ("5", "15", "30", "60", "120", "240")
RESTRICTIONS: Final = {"independent_validation": False, "prompt_tuning": False, "learning": False}


def _horizons(block: dict[str, Any]) -> dict[str, Any]:
    trades = block.get("trades") or block.get("trades_by_horizon") or {}
    direction = block.get("directional_accuracy") or {}
    holds = block.get("holds") or {}
    calib = block.get("calibration") or {}
    out = {}
    for h in HORIZONS:
        t, d, m, c = (
            trades.get(h) or {},
            direction.get(h) or {},
            holds.get(h) or {},
            calib.get(h) or {},
        )
        out[h] = {"trades": t.get("evaluated"), "win_rate": t.get("win_rate"),
                  "avg_net_r": t.get("avg_net_r"), "median_mfe_r": t.get("median_mfe_r"),
                  "median_mae_r": t.get("median_mae_r"), "direction_rate": d.get("rate"),
                  "missed": m.get("missed"), "holds_measurable": m.get("measurable"),
                  "brier": c.get("brier")}  # fmt: skip
    return out


def compact(report: dict[str, Any]) -> dict[str, Any]:
    """The stored form of an evaluation report: metrics only."""
    arms = {}
    for key, block in (report.get("fusion") or {}).items():
        avoided = block.get("avoided_losses") or {}
        arms[key] = {"decisions": block.get("decisions") or {}, "trade_rate": block.get("trade_rate"),
                     "hold_reasons": block.get("hold_reasons") or {}, "by_horizon": _horizons(block),
                     "avoided_losses": {h: (avoided.get(h) or {}).get("count") for h in HORIZONS}}  # fmt: skip
    agents = {
        key: {"decisions": a.get("decisions") or {}, "hold_rate": a.get("hold_rate"),
              "invalid": a.get("invalid"), "errors": a.get("errors"), "by_horizon": _horizons(a)}
        for key, a in (report.get("agents") or {}).items()
    }  # fmt: skip
    keep = ("schema", "authorization_ref", "input_sha256", "mask", "prompt_set_v2",
            "prompt_fingerprint_v2", "fusion_config_sha256", "v1_models", "calls", "spent_usd",
            "cost_by_arm", "caveats", "label")  # fmt: skip
    return {**{k: report.get(k) for k in keep}, "restrictions": report.get("restrictions"),
            "arms": arms, "agents": agents}  # fmt: skip


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if not str(content.get("schema") or "").startswith("techi-a7-"):
        raise cv.VersionError(422, "invalid", "not an A7 experiment report", "schema")
    if content.get("restrictions") != RESTRICTIONS:
        raise cv.VersionError(422, "invalid", "the report must forbid validation, tuning and learning",
                              "restrictions")  # fmt: skip
    if not content.get("authorization_ref"):
        raise cv.VersionError(422, "invalid", "the report must name its data authorization",
                              "authorization_ref")  # fmt: skip
    if not content.get("arms"):
        raise cv.VersionError(422, "invalid", "the report has no arm", "arms")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="A7 shadow experiments",
                               permission=Permission.CONFIGURE))  # fmt: skip


def record(session: Session, username: str, key: str, report: dict[str, Any]) -> dict[str, Any]:
    """``username``: the recording operator (resolved to its id; the permission check is cv's)."""
    actor = session.scalar(select(Operator.id).where(Operator.username == username))
    row = cv.propose(session, actor, KIND, key, compact(report), note="A7 shadow experiment report")
    return cv.view(row, with_content=False)


def listing(session: Session) -> list[dict[str, Any]]:
    """The latest version of every recorded experiment, newest first."""
    rows = [cv.view(cv.get_version(session, KIND, d["key"], d["latest_version"]))
            for d in cv.documents(session, KIND)]  # fmt: skip
    return sorted(rows, key=lambda r: r.get("created_at") or "", reverse=True)
