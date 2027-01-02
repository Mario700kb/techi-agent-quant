"""Research method 3 (``techi-research-method/3``, OD-70, ``docs/phase-3/SF_RESEARCH_METHODOLOGY_V3.md``): how a future study is planned and
judged. NOT ACTIVE: ``ACTIVATED`` is False and nothing that runs reads a verdict from here.

Pure: no database, no file, no network. It adds no test of its own: the statistic is ``confirmatory.hac_t`` and the error budget is
``confirmatory.alpha_for_family``. Results recorded under earlier methods are never judged again with it.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import statistics
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from statistics import NormalDist
from typing import Annotated, Any, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from maq_api.research import confirmatory

METHOD: Final = "techi-research-method/3"
ACTIVATED: Final = False  # the operator's own decision and a reviewed commit
#: false NO-GO of one study, over all its looks
BETA: Final = 0.05
LAST_SHARE: Final = 0.7
POWER_FLOOR: Final = 0.8  # as in ``prereg``
MIN_FIRST_LOOK: Final = confirmatory.MIN_T
MAX_LOOKS: Final = 6
#: sessions with a closed trade a verdict needs; below it a t statistic says nothing, for or against
MIN_ACTIVE: Final = confirmatory.MIN_T
MAX_ABS: Final = 1e6
#: largest loss of one session the rules may allow, in spreads of a session (plan 3 of OD-70): a rare large loss that has not come yet leaves no trace in the values
MAX_LOSS: Final = 2.0
#: the mirror for a NO-GO (plan 4): a rare large gain that has not come yet leaves no trace either
MAX_GAIN: Final = 3.0
#: gold from this day on is protected until the operator decides otherwise (OD-06)
PROTECTED_FROM: Final = date(2026, 8, 10)

PROTOCOL: Final[Mapping[str, str]] = {
    "1_exploration": "Free search on released data. Every variant tried is counted in N_sel as before. Its result is a description, never a GO. "
    "NO-GO when the useful effect is excluded for every variant, each at 0.05 and inside the gain limit; otherwise INCONCLUSIVE, and stage 2 may follow.",
    "2_selection": "One candidate per family: among the variants whose mean is at least the useful effect and stays above zero under stressed costs, the one with the "
    "largest t statistic (confirmatory.hac_t); equal ones by fewer parameters, then by id. No second candidate of the family follows on the same confirmation days.",
    "3_frozen": "Before the first confirmation day is read: rules, code and costs (each by its sha256), family, explored period, confirmation days, looks, useful effect, "
    "design effect, claim number. The plan is bound by its own sha256. The design effect is at most the explored mean less the luck of the best of all variants tried in the family.",
    "4_confirmation": "Only days nobody used to choose or to change the candidate. Claim k of the whole programme has the level 0.05 * 6 / (pi^2 k^2). "
    "Look j of K uses the share 0.3 * 2j / (K (K - 1)) of it, the last look 0.7. At most 6 looks. Days between the looks are not evaluated.",
    "minimum": "The first look comes after at least 100 sessions. A look with fewer than 100 sessions that closed a trade gives no verdict, and its share is lost.",
    "loss_limit": "The plan names the largest loss one session can have by the rules of the strategy, at most 2 spreads of a session. Without such a limit there is no claim. "
    "Gaps and late fills are part of it. A session that loses more ends the chance of a GO.",
    "gain_limit": "A NO-GO needs a plan that names the largest gain one session can have by the rules, at most 3 spreads of a session, and no session that gained more. "
    "Without it the study ends GO or INCONCLUSIVE.",
    "5_paper": "After a GO: one check, after at least 8 weeks and 100 closed trades on new days. The GO ends when the mean is not above zero or the useful effect is "
    "excluded at 0.05. The check is never repeated. It can only take the GO away, never give or repair one.",
    "go": "p of (mean > 0) is at most the level of this look, the mean is at least the useful effect, and the mean under stressed costs is above zero.",
    "no_go": "p of (mean < useful effect) is at most 0.05 times the share of this look: the useful effect is excluded, and the gain limit holds. Asked before GO.",
    "inconclusive": "Neither after the last look. It is no approval and no proof of absence. The days are spent; the same claim is not prolonged.",
    "counting": "A claim counts from the moment its plan is frozen. A claim that ends VOID, BLOCKED or is given up still counts, and the days it read are spent.",
    "family": "A family is a mechanism, not a name. k counts claims, whatever their family: a new family never gives a larger level. A claim inside a closed family names its new "
    "information and the operator's decision. Claims of the earlier confirmatory track are counted.",
    "history_and_paper": "Joined only when the frozen plan names both, history first, both unused by this family, the history released by an operator decision, same rules and same "
    "costs. Exploration days never join. The looks run over the joined days; nothing is weighted afterwards.",
    "reuse": "A confirmation day that was read is spent for every claim frozen after it was read. It may be explored later, never confirmed on again. Claims frozen before the "
    "same new days may share them.",
    "power": "Power is at least 0.8 at the design effect, else the study does not start. The power at the useful effect is stated beside it (describe), so that a likely "
    "INCONCLUSIVE is known beforehand.",
}  # fmt: skip


def _sha(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


PROTOCOL_SHA256: Final = _sha(dict(PROTOCOL))

Verdict = Literal["GO", "NO_GO", "INCONCLUSIVE", "BLOCKED", "NOT_MEASURED", "VOID", "OPEN"]
#: a verdict in the words of the register of studies (``knowledge.Status``); OPEN is no verdict yet
REGISTER_STATUS: Final[Mapping[str, str]] = {"GO": "GO", "NO_GO": "NO_GO", "INCONCLUSIVE": "INCONCLUSIVE", "BLOCKED": "UNTESTED",
                                             "NOT_MEASURED": "NOT_MEASURED", "VOID": "INVALID"}  # fmt: skip
_N: Final = NormalDist()
_Text = Annotated[str, StringConstraints(min_length=3, max_length=500, strip_whitespace=True)]
_Decision = Annotated[str, StringConstraints(pattern=r"^OD-[A-Z0-9][A-Z0-9-]{0,20}$")]
_Day = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
_Sha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
_Positive = Annotated[float, Field(gt=0, le=MAX_ABS, allow_inf_nan=False)]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Period(_Closed):
    """Past days [start, end) with the number of sessions in them."""

    start: _Day
    end: _Day
    sessions: Annotated[int, Field(ge=1)]

    def days(self) -> tuple[date, date]:
        return date.fromisoformat(self.start), date.fromisoformat(self.end)

    @model_validator(mode="after")
    def _plausible(self) -> Self:
        start, end = self.days()
        if end <= start:
            raise ValueError("the end is after the start")
        if self.sessions > sum(
            (start + timedelta(days=d)).weekday() < 5 for d in range((end - start).days)
        ):
            raise ValueError("more sessions than weekdays")
        return self


class History(Period):
    """Past days that take part in the confirmation."""

    released_by: _Decision


class Plan(_Closed):
    """What is fixed before the first confirmation day is read. Effects are means of one session, net of costs, in the unit of the values (e.g. R)."""

    method: Literal["techi-research-method/3"]
    family: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")]
    claim: Annotated[
        int, Field(ge=1)
    ]  # k of the programme, the claims of the earlier track included
    rules_sha256: _Sha
    code_sha256: _Sha
    costs_sha256: _Sha
    unit: Annotated[str, StringConstraints(min_length=1, max_length=30)]
    useful_effect: _Positive
    design_effect: _Positive
    explored: Period
    explored_mean: Annotated[float, Field(allow_inf_nan=False)]
    session_sd: _Positive  # of the explored sessions
    worst_session: _Positive  # largest loss of one session the rules allow, as a positive number
    best_session: _Positive | None = (
        None  # largest gain of one session the rules allow; without it no NO-GO
    )
    variants_tried: Annotated[int, Field(ge=1)]  # of the family, the losers included
    looks: Annotated[
        list[Annotated[int, Field(ge=MIN_FIRST_LOOK)]], Field(min_length=1, max_length=MAX_LOOKS)
    ]
    first_new_day: _Day
    history: History | None = None
    new_information: _Text | None = None
    reopened_by: _Decision | None = None

    @model_validator(mode="after")
    def _order(self) -> Self:
        if any(b <= a for a, b in zip(self.looks, self.looks[1:], strict=False)):
            raise ValueError("looks: rising numbers of sessions")
        first, explored = date.fromisoformat(self.first_new_day), self.explored.days()
        if first < explored[1]:
            raise ValueError("first_new_day: inside the explored period")
        if self.history is not None:
            start, end = self.history.days()
            if start < explored[1] and explored[0] < end:
                raise ValueError("history: overlaps the explored period")
            if first < end:
                raise ValueError("first_new_day: inside the history")
            if self.history.sessions > self.looks[0]:
                raise ValueError("looks: the first one is not inside the history")
        return self

    def sha256(self) -> str:
        return _sha(self.model_dump())


def shares(looks: int) -> tuple[float, ...]:
    """The part of the level each look may use; together exactly 1, whatever the dependence between the looks (Bonferroni)."""
    if looks < 1:
        raise ValueError("at least one look")
    if looks == 1:
        return (1.0,)
    return (
        *((1 - LAST_SHARE) * 2 * j / (looks * (looks - 1)) for j in range(1, looks)),
        LAST_SHARE,
    )


def design_limit(
    explored_mean: float, session_sd: float, explored_sessions: int, variants_tried: int
) -> float:
    """The explored mean less the best result luck alone is expected to give among the variants tried."""
    return explored_mean - confirmatory.expected_max(variants_tried) * session_sd / math.sqrt(
        explored_sessions
    )


def power(effect: float, session_sd: float, sessions: int, claim: int, looks: int) -> float:
    """Chance of a significant last look for a true effect: the t test on the block means of ``hac_t``, its binding part in most cases. In the simulations of
    OD-70 it is a little high: up to 6 points, 1 near 0.8."""
    level, df = (
        confirmatory.alpha_for_family(claim) * shares(looks)[-1],
        max(8, math.isqrt(sessions)) - 1,
    )
    low, high = 0.0, 100.0
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if confirmatory.student_sf(mid, df) > level else (low, mid)
    return _N.cdf(
        (effect / session_sd * math.sqrt(sessions) - high) / math.sqrt(1 + high * high / (2 * df))
    )


def sessions_needed(effect: float, session_sd: float, claim: int, looks: int) -> int:
    low, high = MIN_FIRST_LOOK - 1, MIN_FIRST_LOOK
    while power(effect, session_sd, high, claim, looks) < POWER_FLOOR:
        low, high = high, high * 2
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (
            (low, mid)
            if power(effect, session_sd, mid, claim, looks) >= POWER_FLOOR
            else (mid, high)
        )
    return high


def describe(plan: Plan) -> dict[str, Any]:
    """What the plan can and cannot show, to be read before it is approved."""
    looks, last = len(plan.looks), plan.looks[-1]
    return {"plan_sha256": plan.sha256(), "level_of_the_claim": confirmatory.alpha_for_family(plan.claim), "looks": dict(zip(plan.looks, shares(looks), strict=True)),
            "no_go_possible": plan.best_session is not None and plan.best_session <= MAX_GAIN * plan.session_sd,
            "power_at_design_effect": power(plan.design_effect, plan.session_sd, last, plan.claim, looks),
            "power_at_useful_effect": power(plan.useful_effect, plan.session_sd, last, plan.claim, looks),
            "sessions_for_the_useful_effect": sessions_needed(plan.useful_effect, plan.session_sd, plan.claim, looks)}  # fmt: skip


def parse(body: Mapping[str, Any]) -> Plan:
    """A plan, or ``ValueError`` with the first fault in plain words."""
    try:
        return Plan.model_validate(dict(body))
    except ValidationError as error:
        first = error.errors()[0]
        raise ValueError(f"{'.'.join(map(str, first['loc'])) or 'plan'}: {first['msg']}") from None


def _checked(*series: Sequence[float]) -> None:
    if not all(math.isfinite(v) and abs(v) <= MAX_ABS for x in series for v in x):
        raise ValueError(f"every value is a number up to {MAX_ABS:g}")


def _active(values: Sequence[float], trades: Sequence[int]) -> int:
    """Sessions that closed a trade. The result of a session is that of the trades closed in it, all their costs included, so a result without one is
    a fault of the data."""
    if len(values) != len(trades) or any(
        n < 0 or (n == 0 and v != 0) for v, n in zip(values, trades, strict=True)
    ):
        raise ValueError("trades: the number of closed trades of every session, and no result without one")  # fmt: skip
    return sum(n > 0 for n in trades)


def _can_exclude(values: Sequence[float], best: float | None, spread: float) -> bool:
    return best is not None and best <= MAX_GAIN * spread and max(values) <= best


def problems(plan: Plan, explored: Sequence[float], trades: Sequence[int], *, today: date, claims_before: int, spent: Sequence[tuple[date, date]] = (),
             closed: Sequence[str] = ()) -> list[str]:  # fmt: skip
    """Why this study may not start. ``explored`` and ``trades``: the sessions of the candidate the plan's figures come from; ``claims_before``: every claim the programme
    ever counted; ``spent``: the days [start, end) of every confirmation that was read; ``closed``: the ended families this idea is in, found by the server
    and not by its author. New days start after ``today``, so nobody can have read them."""
    _checked(explored)
    active = _active(explored, trades)
    if len(explored) < 2:
        return ["explored: no sessions, the plan's figures cannot be checked"]
    out = []
    if len(explored) != plan.explored.sessions or not all(
        math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-12)
        for a, b in (
            (statistics.fmean(explored), plan.explored_mean),
            (statistics.stdev(explored), plan.session_sd),
        )
    ):
        out.append("explored: the plan's sessions, mean or spread are not those of the values")
    if date.fromisoformat(plan.first_new_day) <= today:
        out.append("first_new_day: new days start after the plan is frozen")
    if plan.claim != claims_before + 1:
        out.append(f"claim: the next number of the programme is {claims_before + 1}")
    if plan.design_effect < plan.useful_effect:
        out.append("design_effect: smaller than the useful effect, a GO would not be worth having")
    limit = design_limit(
        plan.explored_mean, plan.session_sd, plan.explored.sessions, plan.variants_tried
    )
    if plan.design_effect > limit:
        out.append(
            f"design_effect: at most {limit:.4g} after the luck of the best of {plan.variants_tried}"
        )
    if plan.worst_session > MAX_LOSS * plan.session_sd:
        out.append(f"worst_session: the rules may lose at most {MAX_LOSS:g} spreads in one session")
    if min(explored) < -plan.worst_session:
        out.append("worst_session: an explored session lost more")
    if plan.best_session is not None and max(explored) > plan.best_session:
        out.append("best_session: an explored session gained more")
    got = power(plan.design_effect, plan.session_sd, plan.looks[-1], plan.claim, len(plan.looks))
    if got < POWER_FLOOR:
        need = sessions_needed(plan.design_effect, plan.session_sd, plan.claim, len(plan.looks))
        out.append(
            f"power: {got:.0%} at the design effect, {POWER_FLOOR:.0%} needs {need} sessions"
        )
    if active * plan.looks[-1] < MIN_ACTIVE * len(explored):
        out.append(
            f"looks: at its explored pace the candidate has fewer than {MIN_ACTIVE} sessions with a closed trade at the last look"
        )
    if closed and not (plan.new_information and plan.reopened_by):
        out.append(
            f"family: inside the ended {', '.join(closed)}; it needs new information and the operator's decision"
        )
    if plan.history is not None:
        start, end = plan.history.days()
        if end > PROTECTED_FROM:
            out.append(f"history: the days from {PROTECTED_FROM} on are protected")
        if any(start < b and a < end for a, b in spent):
            out.append("history: days of an earlier confirmation are spent")
    return out


def explore(useful_effect: float, variants: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Stage 1: what a search may conclude. Each variant: ``values`` and ``trades`` of every session, ``best_session`` as in the plan. Every variant has to be
    excluded for a NO-GO, so their number needs no correction. Never a GO."""
    _checked(*(v["values"] for v in variants.values()))
    active = {name: _active(v["values"], v["trades"]) for name, v in variants.items()}
    if not any(active.values()):
        return {"method": METHOD, "verdict": "NOT_MEASURED", "not_excluded": sorted(variants)}
    left = [name for name, v in variants.items()
            if active[name] < MIN_ACTIVE or not _can_exclude(v["values"], v.get("best_session"), statistics.stdev(v["values"]))
            or confirmatory.hac_t([useful_effect - x for x in v["values"]])["p_one_sided"] > BETA]  # fmt: skip
    return {
        "method": METHOD,
        "verdict": "INCONCLUSIVE" if left else "NO_GO",
        "not_excluded": sorted(left),
    }


def select(candidates: Sequence[Mapping[str, Any]], useful_effect: float) -> str | None:
    """Stage 2. Each candidate: ``id``, ``parameters`` (number of free ones), ``values`` and ``stressed`` (net result of every session),
    ``trades`` (closed in it)."""
    _checked(*(c[k] for c in candidates for k in ("values", "stressed")))
    able = [
        c
        for c in candidates
        if _active(c["values"], c["trades"]) >= MIN_ACTIVE
        and statistics.fmean(c["values"]) >= useful_effect
        and statistics.fmean(c["stressed"]) > 0
    ]
    ranked = sorted(
        able, key=lambda c: (-confirmatory.hac_t(c["values"])["t_stat"], c["parameters"], c["id"])
    )
    return str(ranked[0]["id"]) if ranked else None


def _check_days(plan: Plan, days: Sequence[date]) -> None:
    if any(b <= a for a, b in itertools.pairwise(days)):
        raise ValueError("days: in order of time, each once")
    past = days[: plan.history.sessions] if plan.history else ()
    if plan.history:
        start, end = plan.history.days()
        if any(not start <= d < end for d in past):
            raise ValueError("days: the plan names its history first, with all its sessions")
    if any(d < date.fromisoformat(plan.first_new_day) for d in days[len(past) :]):
        raise ValueError("days: a day before the first new day of the plan")


def judge(plan: Plan, days: Sequence[date], values: Sequence[float], stressed: Sequence[float], trades: Sequence[int], *, void: str | None = None,
          blocked: str | None = None) -> dict[str, Any]:  # fmt: skip
    """The verdict of stage 4 from the confirmation sessions (a session that closed no trade is 0). Every planned look that was reached is read again from the start
    and the first verdict stands, so an earlier look cannot be forgotten and a later one cannot overrule it."""
    base: dict[str, Any] = {
        "method": METHOD,
        "protocol_sha256": PROTOCOL_SHA256,
        "plan_sha256": plan.sha256(),
        "binding": ACTIVATED,
        "looks": [],
    }
    if void:
        return {**base, "verdict": "VOID", "reason": void}
    if blocked:
        if values:
            raise ValueError("blocked: there are values, so there is a verdict")
        return {**base, "verdict": "BLOCKED", "reason": blocked}
    if not len(days) == len(values) == len(stressed):
        raise ValueError("one day and one stressed value for every session")
    _checked(values, stressed)
    _active(values, trades)
    _check_days(plan, days)
    if not values:
        return {**base, "verdict": "NOT_MEASURED", "reason": "no confirmation session"}
    alpha = confirmatory.alpha_for_family(plan.claim)
    for share, sessions in zip(shares(len(plan.looks)), plan.looks, strict=True):
        if len(values) < sessions:
            return {
                **base,
                "verdict": "OPEN",
                "reason": "before the next look",
                "next_look": sessions,
            }
        x = values[:sessions]
        if (active := _active(x, trades[:sessions])) < MIN_ACTIVE:
            base["looks"].append(
                {"sessions": sessions, "with_a_closed_trade": active, "checks": None}
            )
            continue
        up = confirmatory.hac_t(x)
        down = confirmatory.hac_t([plan.useful_effect - v for v in x])
        excludable = _can_exclude(x, plan.best_session, plan.session_sd)
        worst = statistics.fmean(stressed[:sessions])
        checks = {
            "significant": up["p_one_sided"] <= alpha * share,
            "useful": up["mean"] >= plan.useful_effect,
            "stressed_costs": worst > 0,
            "loss_limit_held": min(x) >= -plan.worst_session,
        }
        base["looks"].append({"sessions": sessions, "with_a_closed_trade": active, "mean": up["mean"], "p": up["p_one_sided"], "level": alpha * share,
                              "p_useful_excluded": down["p_one_sided"], "level_useful_excluded": BETA * share, "gain_limit_held": excludable, "stressed_mean": worst, "checks": checks})  # fmt: skip
        if excludable and down["p_one_sided"] <= BETA * share:
            return {**base, "verdict": "NO_GO", "reason": "the useful effect is excluded"}
        if all(checks.values()):
            return {**base, "verdict": "GO", "reason": "statistical and economic criteria met"}
    few = not any(look["checks"] for look in base["looks"])
    return {**base, "verdict": "INCONCLUSIVE", "reason": f"fewer than {MIN_ACTIVE} sessions with a closed trade" if few else
            "the evidence neither shows nor excludes the useful effect"}  # fmt: skip


def paper_check(
    plan: Plan, values: Sequence[float], *, closed_trades: int, weeks: float
) -> dict[str, Any]:
    """Stage 5, once, on days after the GO. ``keeps_go`` is never more than the GO of stage 4."""
    _checked(values)
    if closed_trades < 100 or weeks < 8 or len(values) < 40:
        return {
            "complete": False,
            "keeps_go": None,
            "reason": "8 weeks and 100 closed trades are needed",
        }
    down = confirmatory.hac_t([plan.useful_effect - v for v in values])
    checks = {
        "mean_above_zero": statistics.fmean(values) > 0,
        "useful_effect_possible": down["p_one_sided"] > BETA,
    }
    return {"complete": True, "keeps_go": all(checks.values()), "checks": checks}
