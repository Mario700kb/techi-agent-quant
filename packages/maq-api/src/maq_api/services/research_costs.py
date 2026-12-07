"""A6: the versioned trading-cost register ``techi-cost-profile/3`` (``config_versions`` kind ``research_cost_profile``).

Every cost component states its basis, and the basis decides what it may hold:

* ``observed``: measured from recorded data; it names its source (the sha256 of the dataset or evidence it was
  measured on) and the period;
* ``modeled``: an assumption; it states the assumption in words (e.g. "public price, not verified on an account
  statement");
* ``unavailable``: no value (``null``); never estimated, never borrowed from another period or broker.

Components: spread by session, commission per lot round turn, slippage, execution latency, swap long/short (financing),
plus the account specification and stress scenarios. Stress scenarios are MODELED multipliers or additions applied on
top of a profile; they never replace an observed value. The recorded factory profiles (``factory/cost_models.py``,
``techi-cost-profile/1`` Standard and ``/2`` Raw) stay as they are; this register adds historical profiles beside them.
Observed spreads come only from tick data (bid/ask); bar spreads are broker-reported bar fields (techi-bar-spread/2), never an execution cost.
H7: a modeled swap needs ``financing`` (``services.research_financing``, ``techi-financing-model/1``): the swap of ONE
documented broker specification of the account's server, applied as a constant current-specification assumption
(historical rates unavailable); a scenario may then stress it (``swap_cost_multiplier``).
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.factory.market_research import BUCKETS, session_bucket
from maq_api.permissions import Permission
from maq_api.services import config_versions as cv

KIND: Final = "research_cost_profile"
FORMAT: Final = "techi-cost-profile/3"
BASES: Final = ("observed", "modeled", "unavailable")
COMPONENTS: Final = ("commission_per_lot_round_turn", "slippage_points", "latency_ms", "swap_long_points",
                     "swap_short_points")  # fmt: skip
ACCOUNT_TYPES: Final = ("standard", "raw")
SHA = re.compile(r"^[0-9a-f]{64}$")
STANDARD_SCENARIOS: Final = {
    "spread_x1_5": {"spread_multiplier": 1.5}, "spread_x2": {"spread_multiplier": 2.0},
    "slippage_plus_1pt": {"slippage_add_points": 1.0}, "commission_plus_20pct": {"commission_multiplier": 1.2},
    "combined_stress": {"spread_multiplier": 2.0, "slippage_add_points": 1.0, "commission_multiplier": 1.2},
}  # fmt: skip


#: OD-33 operational account baseline evidence (statement of 2026-12-02, no trades): operational accounting ONLY. It is
#: never a cost source, a research dataset or AI learning input; it proves no commission (no trade was executed).
OPERATIONAL_ONLY_EVIDENCE: Final = (
    "docs/evidence/operations/OD33_EA_SCALPING_ACCOUNT_BASELINE_2026-12-02.json"
)
OPERATIONAL_ONLY_SHA256: Final = frozenset(
    {"fda302bf17dc52ebcb06c52d8bd37398246a6aa5e413b2cf23c3a276583b8f26"}
)


def _bad(message: str, field: str) -> cv.VersionError:
    return cv.VersionError(422, "invalid_cost_profile", message, field)


def restricted_sources(session: Session) -> dict[str, str]:
    """Sources an OBSERVED cost may never name: third-party feeds (never a broker account's execution cost) and the
    operational-only account evidence (OD-33)."""
    out = dict.fromkeys(
        OPERATIONAL_ONLY_SHA256,
        "operational account evidence (OD-33): restricted to operational accounting",
    )
    for d in cv.documents(session, "research_dataset"):
        c = cv.get_version(session, "research_dataset", d["key"], d["latest_version"]).content
        if c.get("source_kind") == "third_party":
            why = f"a third-party feed ({c.get('source')}): never an execution cost of a broker account"
            out[str(c.get("sha256"))] = why
            if (c.get("derived_from") or {}).get("source_sha256"):
                out[str(c["derived_from"]["source_sha256"])] = why
    return out


def _component(name: str, c: Any, restricted: dict[str, str] | None = None, account_type: str = "") -> None:
    if not isinstance(c, dict) or c.get("basis") not in BASES:
        raise _bad(
            f"{name}: {{value, unit, basis, source|assumption}} with basis observed/modeled/unavailable",
            name,
        )
    basis, value = c["basis"], c.get("value")
    if basis == "unavailable":
        if value is not None:
            raise _bad(f"{name}: an unavailable value is null (never estimated)", name)
        return
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise _bad(f"{name}: a number", name)
    if not isinstance(c.get("unit"), str) or not c["unit"]:
        raise _bad(f"{name}: a unit", name)
    if basis == "observed":
        if not (isinstance(c.get("source"), str) and SHA.match(c["source"])):
            raise _bad(
                f"{name}: an observed value names its source dataset or evidence (sha256)", name
            )
        if not isinstance(c.get("period"), str) or not c["period"]:
            raise _bad(f"{name}: an observed value names its period", name)
        if restricted and c["source"] in restricted:
            raise _bad(f"{name}: source refused: {restricted[c['source']]}", name)
    if name == "commission_per_lot_round_turn" and basis == "modeled" and value == 0 and account_type != "standard":
        raise _bad(f"{name}: zero commission is never assumed (OD-33): unavailable or a stated non-zero model",
                   name)  # fmt: skip
    if basis == "modeled" and not (
        isinstance(c.get("assumption"), str) and len(c["assumption"]) >= 10
    ):
        raise _bad(f"{name}: a modeled value states its assumption", name)


def _validate(content: dict[str, Any], session: Session) -> dict[str, Any]:
    allowed = {"format", "name", "account", "spread_by_session", "components", "scenarios", "note", "financing"}
    extra = set(content) - allowed
    if extra:
        raise _bad(f"unknown field {sorted(extra)[0]}", sorted(extra)[0])
    if content.get("format") != FORMAT:
        raise _bad("not a techi-cost-profile/3 document", "format")
    if not isinstance(content.get("name"), str) or not 1 <= len(content["name"]) <= 80:
        raise _bad("name: 1..80 characters", "name")
    account = content.get("account")
    if (
        not isinstance(account, dict)
        or account.get("type") not in ACCOUNT_TYPES
        or not account.get("server")
    ):
        raise _bad("account: {broker, server, type standard|raw, currency, leverage}", "account")
    spreads = content.get("spread_by_session")
    if not isinstance(spreads, dict) or set(spreads) - set(BUCKETS):
        raise _bad(f"spread_by_session: keys among {', '.join(BUCKETS)}", "spread_by_session")
    restricted = restricted_sources(session)
    for name, c in spreads.items():
        _component(f"spread_by_session.{name}", c, restricted)
    components = content.get("components")
    if not isinstance(components, dict) or set(components) != set(COMPONENTS):
        raise _bad(f"components: exactly {', '.join(COMPONENTS)}", "components")
    for name, c in components.items():
        # OD-33 C (2026-12-03): a Standard account carries no per-lot commission (its cost is in the wider spread), so a
        # MODELED zero commission with a stated assumption is accepted for account type standard only
        _component(name, c, restricted, str(account["type"]))
    financed = _financing(content, account, components)
    scenarios = content.get("scenarios")
    if not isinstance(scenarios, dict):
        raise _bad("scenarios: modeled stress scenarios", "scenarios")
    for name, s in scenarios.items():
        if not isinstance(s, dict) or set(s) - {
            "spread_multiplier",
            "slippage_add_points",
            "commission_multiplier",
            "swap_cost_multiplier",
        }:
            raise _bad(
                f"scenario {name}: spread_multiplier / slippage_add_points / commission_multiplier"
                " / swap_cost_multiplier",
                "scenarios",
            )
        if "swap_cost_multiplier" in s and not financed:  # H7: a financing stress needs a modeled financing
            raise _bad(f"scenario {name}: swap_cost_multiplier needs a financing model (financing)", "scenarios")
        if any(
            not isinstance(v, int | float) or v < (1 if k.endswith("multiplier") else 0)
            for k, v in s.items()
        ):
            raise _bad(f"scenario {name}: a stress never lowers a cost", "scenarios")
    return content


def _financing(content: dict[str, Any], account: dict[str, Any], components: dict[str, Any]) -> bool:
    """H7: a MODELED swap exists only with its documented broker specification (``financing``,
    ``techi-financing-model/1``: the constant current-specification assumption, historical rates unavailable); a bare
    assumption is refused (it would invent financing). An observed swap names its source as before. True = financed."""
    from maq_api.services import research_financing as fin

    block = content.get("financing")
    swaps = [components.get(k) or {} for k in fin.SWAP_KEYS]
    if block is None:
        if any(c.get("basis") == "modeled" for c in swaps):
            raise _bad("a modeled swap needs its documented broker symbol specification (financing, "
                       f"{fin.MODEL_FORMAT}); historical swap rates are never estimated", "financing")  # fmt: skip
        return False
    try:
        fin.validate(block, server=account.get("server"), comps=components)
    except fin.FinancingError as error:
        raise _bad(str(error), "financing") from None
    return True


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Trading cost profiles",
                               permission=Permission.CONFIGURE))  # fmt: skip


def session_spreads(
    ticks: Iterable[tuple[datetime, float, float]], *, point: float, source: str, period: str
) -> dict[str, Any]:
    """OBSERVED spread per session from tick data (UTC time, bid, ask): median and p90 in points; a session without ticks
    is ``unavailable``. Bar spreads are never accepted here."""
    by: dict[str, list[float]] = defaultdict(list)
    for when, bid, ask in ticks:
        if ask > bid > 0:
            by[session_bucket(when)].append((ask - bid) / point)
    out: dict[str, Any] = {}
    for bucket in BUCKETS:
        values = sorted(by.get(bucket, []))
        if not values:
            out[bucket] = {"value": None, "basis": "unavailable"}
            continue
        p90 = values[min(len(values) - 1, int(0.9 * (len(values) - 1)))]
        out[bucket] = {"value": round(statistics.median(values), 3), "p90": round(p90, 3), "ticks": len(values),
                       "unit": "points", "basis": "observed", "source": source, "period": period}  # fmt: skip
    return out


def create(session: Session, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    n = len(cv.documents(session, KIND)) + 1
    content = {**body, "format": FORMAT}
    return cv.view(
        cv.propose(session, actor, KIND, f"cp-{n:04d}", content, note="cost profile registered")
    )


def listing(session: Session) -> list[dict[str, Any]]:
    out = []
    for d in cv.documents(session, KIND):
        row = cv.get_version(session, KIND, d["key"], d["latest_version"])
        out.append({**cv.view(row), "versions": d["latest_version"]})
    return out
