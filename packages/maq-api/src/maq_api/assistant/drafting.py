"""From an idea in the one chat to a tested strategy, without results of the protected period shaping the rules.

The chat has seen results, so it never writes rules. It proposes a research BRIEF: four choices from closed lists. After the operator
confirms, a separate session with development evidence only writes one draft. What the platform knows about that idea (the same rules, a
tested mechanism, earlier studies) goes to the operator's card, never into the session. Registration and test are one approval.

Evidence first (OD-62): the studies of an idea are on the card BEFORE a session writes anything, and an idea that was tested on the same
market needs a written reason what is new. That reason is for the operator only. No idea is blocked for want of a positive study.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, union
from sqlalchemy.orm import Session

from maq_api.assistant import tasks
from maq_api.db.models import FactoryStrategyVersion, FactoryTrial, ResearchEvidence, StrategyDraft
from maq_api.factory import mechanisms

if TYPE_CHECKING:
    from maq_api.assistant.tools import Call

log = logging.getLogger(__name__)

#: the entry ideas a session can write with the shipped indicators; an unknown one is refused by the argument model
Mechanism = Literal["average_fade", "band_break", "band_fade", "breakout_level", "di_cross", "extreme_fade", "failed_break", "ma_cross", "oscillator",
                    "pullback_touch", "range_expansion_bar", "session_range_break", "strength_cross", "volatility_cross"]  # fmt: skip
#: what a session gets, and nothing else: closed words of this file and of the briefs' lists
SESSION_TEXT: Final = """Write ONE strategy draft for research.
Instrument: {instrument}. Timeframe: {timeframe}. Trading style: {style} (a position is held {low} to {high} bars, so exits.max_bars must be in that range).
Entry idea: {mechanism}, meaning: {means}.
Template version to copy the frozen sections from: {template}.
1. Read the template with inspect_strategy, then get_learning_insights for it, then get_test_inputs.
2. Think of an economic reason why this entry idea could pay more than its costs, and of what would prove it wrong.
3. Store it once with create_strategy_draft. If the tool refuses, correct the named problem and try again.
4. Check it with check_strategy_feasibility.
Then say in at most five sentences what the draft does, why, and what would prove it wrong. If no honest draft is possible, store none and say why."""


#: OD-62: what a draft of this tool is, and what it is measured against. Fixed before the draft exists; both are read from the platform's rules.
STANDING: Final = "Exploratory: development data that earlier studies have used. It can refuse an idea; only an independent period can confirm one."
BASELINE: Final = "A profit after all costs (G1), and more than 95 % of 200 random strategies with the same number of trades, sides, holding times and costs (G2). Beating chance alone is no edge."


class BriefArgs(BaseModel):
    """Only the four choices travel to the session, whatever the chat has seen; ``new_information`` stays on the operator's card."""

    model_config = ConfigDict(extra="forbid")
    instrument: Literal["XAUUSD"] = "XAUUSD"
    timeframe: Literal["M5", "M15", "H1"]
    style: Literal["scalping", "intraday"]
    mechanism: Mechanism = Field(description="The entry idea: " + "; ".join(f"{k} = {v}" for k, v in mechanisms.MEANING.items()))
    recommendation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", description="The recommendation this comes from, if any")
    new_information: str | None = Field(default=None, min_length=20, max_length=500, description="What this adds to the studies already "
                                        "recorded. Needed when the idea was tested on this market; read by the operator, never by the session")  # fmt: skip


class TestArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    reason: str = Field(min_length=20, max_length=500, description="Why this test is worth a counted trial")


def index_of(ctx: Any) -> dict[str, Any]:
    from maq_api.routes.research import _ApiStore

    return dict(_ApiStore(ctx.settings.research_store_dir).index())


def template_for(db: Session, instrument: str, timeframe: str, style: str) -> dict[str, Any] | None:
    """The first registered generator-ready template of this instrument and timeframe whose own time exit fits the style, else the first
    of the timeframe. A fixed rule: it reads no result."""
    from maq_api.research import campaigns, styles

    ready = [t for t in campaigns.ai_templates(db) if t["instrument"] == instrument and t["timeframe"] == timeframe]
    fits = [t for t in ready if not styles.spec_problems(style, campaigns._spec_of(db, t["template"]) or {})]
    return next(iter(fits or ready), None)


def studies(mechanism: list[str], instrument: str, timeframe: str) -> dict[str, Any]:
    """The recorded studies of an idea, for a card that has no comparison with the registered versions."""
    records = related(mechanism, instrument, timeframe)
    known = any(r["tested"] and r["same_instrument"] is not False for r in records)
    return {"level": "known_mechanism" if known else "new", "mechanism": ", ".join(mechanism), "same_mechanism": None, "records": records[:8]}


def evidence_first(style: str, instrument: str, timeframe: str, triggers: Iterable[str] = ()) -> dict[str, Any]:
    """What the operator reads before anything is written or tested (OD-62). It blocks nothing: the approval of the test (password and
    code) is the exception a closed family asks for."""
    from maq_api.research import knowledge

    found = knowledge.ended_for(instrument, timeframe, style, triggers)
    inside = "; ".join(f"{e.family.decision} ({e.family.title})" for e in found if not e.open_points)
    near = "; ".join(f"{e.family.title} ({e.family.decision}). Not settled: {', '.join(e.open_points)}" for e in found if e.open_points)
    return {"standing": STANDING, "baseline": BASELINE, **({"closed_family": inside} if inside else {}), **({"near_family": near} if near else {})}


def _known(args: BriefArgs) -> dict[str, Any]:
    """An idea tested on this market makes a written reason necessary; the reason is not judged here."""
    from maq_api.assistant.tools import ToolRefused

    known = studies([args.mechanism], args.instrument, args.timeframe)
    if known["level"] == "known_mechanism" and args.new_information is None:
        tested = [r["id"] for r in known["records"] if r["tested"] and r["same_instrument"] is not False]
        raise ToolRefused("new_information_needed", f"tested before: {', '.join(tested[:5])}. Read them with search_studies, "
                          "then say in new_information what this adds, or propose nothing")  # fmt: skip
    return known


def propose_brief(call: Call, args: BriefArgs) -> Any:
    from maq_api.assistant import config
    from maq_api.assistant.tools import ToolRefused
    from maq_api.research import styles

    if styles.max_bars_range(args.style, args.timeframe) is None:
        raise ToolRefused("style_timeframe", f"the {args.style} style does not cover {args.timeframe}")
    known, only_card = _known(args), {"recommendation_id", "new_information"}
    with call.ctx.database.session() as db:
        found = template_for(db, args.instrument, args.timeframe, args.style)
        if found is None:
            raise ToolRefused("no_template", f"no registered template can carry a new {args.timeframe} strategy on this server")
        _origin(db, args.recommendation_id)
        try:
            tasks.check_draft_quota(db, config.stored(db)[0])
        except tasks.TaskRefused as error:
            raise ToolRefused(error.code, error.message) from None
        row = db.get(FactoryStrategyVersion, found["template"])
        assert row is not None
        brief = {**args.model_dump(exclude=only_card), "template_version_id": row.id}
        card = {"brief": {**args.model_dump(exclude=only_card), "mechanism_means": mechanisms.MEANING[args.mechanism],
                          "template": {"strategy_id": row.strategy_id, "version": row.version_label}, "source": "informed_chat"},
                "diversity": known, "evidence": {**evidence_first(args.style, args.instrument, args.timeframe, [args.mechanism]), "new_information": args.new_information}}  # fmt: skip
        return tasks.prepare(db, call, tasks.BRIEF, f"Research brief: {args.mechanism} {args.instrument} {args.timeframe} {args.style}",
                             "A separate session writes one draft from this brief. It registers nothing and tests nothing.",
                             {**brief, "card": card, "recommendation_id": args.recommendation_id})  # fmt: skip


def _origin(db: Session, recommendation_id: str | None) -> None:
    from maq_api.assistant.tools import ToolRefused
    from maq_api.db.models import AssistantTask

    if recommendation_id is not None:
        row = db.get(AssistantTask, recommendation_id)
        if row is None or row.kind != tasks.RECOMMENDATION:
            raise ToolRefused("unknown_recommendation", "no recommendation has this id")


def note_of(session: str | None) -> str:
    """What a draft says about its origin: how the one draft of a session is found again."""
    return f"assistant {session or ''}".strip()


def session_text(brief: Mapping[str, Any]) -> str:
    """Built from the brief's closed values only."""
    from maq_api.research import styles

    args = BriefArgs(**{k: brief[k] for k in ("instrument", "timeframe", "style", "mechanism")})
    bars = styles.max_bars_range(args.style, args.timeframe)
    assert bars is not None
    return SESSION_TEXT.format(**args.model_dump(exclude={"recommendation_id", "new_information"}), low=bars[0], high=bars[1], means=mechanisms.MEANING[args.mechanism],
                               template=brief["template_version_id"])  # fmt: skip


def brief_problem(brief: Mapping[str, Any], spec: Mapping[str, Any], template_id: str) -> tuple[str, str] | None:
    """The draft must be the idea the operator confirmed. The reasons name rules only, never a result."""
    from maq_api.research import styles

    if template_id != brief["template_version_id"]:
        return "other_template", f"use the template of the brief: {brief['template_version_id']}"
    core = mechanisms.classify(spec, mechanisms.LATEST)["core"]
    if brief["mechanism"] not in core:
        return "other_mechanism", f"the brief asks for {brief['mechanism']}; these entries are read as {', '.join(core) or 'no known trigger'}"
    problems = styles.spec_problems(brief["style"], spec)
    return ("outside_style", problems[0]) if problems else None


# ------------------------------------------------------------------------------------------- what the platform knows about it
_FLIP: Final = {"gt": "lt", "lt": "gt", "ge": "le", "le": "ge", "cross_above": "cross_below", "cross_below": "cross_above"}


def rules_identity(spec: Any) -> str:
    """The rules by what they compute. A session names its indicators itself, so a name says nothing: every reference is replaced by a digest
    of the definition (``candidates.rule_fingerprint`` compares names, which is right for the generator's fixed catalog only). Only the
    fields that ARE references are read as such, and each indicator is hashed once."""
    from maq_api.factory.spec import PRICE_ONLY_KINDS

    d = spec.model_dump(mode="json", exclude_none=True)
    known, digests = d["indicators"], {}

    def sha(value: Any) -> str:
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def ref(name: Any) -> Any:
        """A digest for an indicator; a price field or a number as it is. The specification has checked that there is no cycle."""
        if not isinstance(name, str) or name not in known:
            return name
        if name not in digests:
            of = {k: v for k, v in known[name].items() if k != "source" or known[name]["kind"] not in PRICE_ONLY_KINDS}  # there it is not read
            digests[name] = "#" + sha({k: ref(v) if k in ("source", "subtrahend", "level") else v for k, v in of.items()})
        return digests[name]

    def operand(value: Any) -> Any:
        return {**value, "of": ref(value["of"])} if isinstance(value, dict) else ref(value)

    def conditions(found: list[dict[str, Any]] | None) -> list[str]:
        out = set()
        for c in found or []:
            c = {k: operand(v) if k in ("left", "right") else v for k, v in c.items()}
            if c["op"] in _FLIP and not isinstance(c["right"], (int, float)) and sha(c["left"]) > sha(c["right"]):
                c = {"op": _FLIP[c["op"]], "left": c["right"], "right": c["left"]}
            out.add(sha(c))
        return sorted(out)

    exits = {**d["exits"], "atr": ref(d["exits"]["atr"])}
    if "stop_level" in exits:
        exits["stop_level"] = {side: ref(v) for side, v in exits["stop_level"].items()}
    if "max_stop_distance" in exits:
        exits["max_stop_distance"] = operand(exits["max_stop_distance"])
    if "exit_when" in exits:
        exits["exit_when"] = {side: conditions(v) for side, v in exits["exit_when"].items()}
    entries = sorted([e["side"], conditions(e["all"]), str(ref(e.get("once_per")))] for e in d["entries"])
    return sha([d["instrument"], d["timeframe"], entries, exits, d.get("filters"), d.get("entry_conflict")])


def same_rules(db: Session, spec: Any) -> str | None:
    """The registered version with the same rules on the same chart, whatever its names, texts or condition order."""
    from maq_api.factory.spec import load

    mine, v = rules_identity(spec), FactoryStrategyVersion
    for row in db.scalars(select(v).where(v.instrument == spec.instrument, v.timeframe == spec.timeframe)):
        try:
            if rules_identity(load(row.spec)) == mine:
                return row.id
        except (ValueError, KeyError):  # a version of a format this release cannot read
            continue
    return None


def diversity(db: Session, spec: Mapping[str, Any]) -> dict[str, Any]:
    """For the operator's card: has this idea been tested before, under any name, and what do the studies say."""
    mine = mechanisms.classify(spec, mechanisms.LATEST)
    tested = set(db.scalars(union(select(ResearchEvidence.strategy_version),
                                  select(FactoryTrial.strategy_version_id).where(FactoryTrial.kind == "backtest"))))  # fmt: skip
    same, variants = [], 0
    for row in db.scalars(select(FactoryStrategyVersion).where(FactoryStrategyVersion.instrument == spec.get("instrument"))):
        if row.id not in tested:
            continue
        other = mechanisms.classify(row.spec, mechanisms.LATEST)
        if other["signature"] == mine["signature"]:
            same.append(row.id)
            variants += row.timeframe == spec.get("timeframe") and other["variant_signature"] == mine["variant_signature"]
    records = related(mine["core"], str(spec.get("instrument")), str(spec.get("timeframe")))
    measured = any(r["tested"] and r["same_instrument"] is not False for r in records)  # a study that was only planned tested nothing
    level = "tested_variant" if variants else "known_mechanism" if same or measured else "new"
    return {"level": level, "mechanism": mine["key"], "same_mechanism": len(same), "same_variant": variants, "records": records[:8]}


def related(triggers: list[str], instrument: str | None, timeframe: str | None) -> list[dict[str, Any]]:
    """The recorded studies of the same kind of idea. A register that cannot be read is said, never taken for "nothing known"."""
    from maq_api.assistant.tools import ToolRefused
    from maq_api.research import knowledge

    try:
        found = knowledge.related_to(triggers, instrument, timeframe)
    except (knowledge.KnowledgeError, ValueError) as error:
        raise ToolRefused("studies_unreadable", str(error)[:200]) from None
    return [{k: r.get(k) for k in ("id", "title", "status", "date", "tested", "same_instrument", "same_timeframe")} for r in found]


def known_to_fail(db: Session, version_like: Mapping[str, Any], template_id: str) -> str | None:
    """The rule new campaigns already have (``candidates.DIVERSITY``): a tested variant of a mechanism that failed every time."""
    from maq_api.factory import candidates
    from maq_api.research import campaigns

    block = campaigns.history_block(db, "assistant", template_id, diversity=True)
    return next(iter(candidates.diversity_problems(candidates.mechanism_signature(version_like), block)), None)


# --------------------------------------------------------------------------------------------------------- register and test
def test_body(name: str, versions: list[str], reason: str, defaults: Mapping[str, Any]) -> dict[str, Any]:
    """A zero-AI campaign with the registered inputs of a new test (OD-42): nothing in it is chosen by the model but the versions."""
    runs = len(versions) * int(defaults["limits"]["backtests_per_version"])
    return {"name": name, "mode": "existing", "strategies": versions, "roles": {v: {"kind": "independent_hypothesis"} for v in versions},
            "generation": None, "development": defaults["development"], "robustness": defaults["robustness"],
            "limits": {"max_generated": 0, "max_iterations": 0, "max_backtests": runs, "max_duration_hours": 72, "max_ai_usd": 0.0},
            "exploratory_paper": {"auto_enroll": False, "max_strategies": 0}, "seed": 1, "note": reason,
            "lifecycle": {"automatic": False}}  # fmt: skip


def inputs(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    from maq_api.assistant.tools import ToolRefused
    from maq_api.research import campaigns

    index = index_of(ctx)
    defaults = campaigns.resolved_defaults(index)
    if defaults["problems"]:
        raise ToolRefused("inputs_missing", "a registered dataset or cost profile of a new test is missing on this server")
    return index, defaults


def accepted(checked: Mapping[str, Any]) -> None:
    from maq_api.assistant.tools import ToolRefused

    if checked["valid"] is not True:
        problems = "; ".join(str(p.get("message")) for p in checked["problems"]) or "the research record is busy, try again"
        raise ToolRefused("campaign_refused", problems[:600])


def plan(body: Mapping[str, Any], defaults: Mapping[str, Any]) -> dict[str, Any]:
    return {"runs": body["limits"]["max_backtests"], "trials": len(body["strategies"]), "ai_usd": 0,
            "scenarios": [defaults["development"]["gating_scenario"], *defaults["development"]["stress_scenarios"]],
            "cost_profile": defaults["development"]["cost_profile"], "max_duration_hours": body["limits"]["max_duration_hours"]}  # fmt: skip


def trials(call: Call, new: int, runs: int) -> dict[str, Any]:
    """The programme's counts now, and at most after the test. They only grow; a missing count is shown as missing."""
    from maq_api.research import campaigns
    from maq_api.research.ledger_cache import DisplayBusy, heavy_turn

    try:
        with heavy_turn(), call.ctx.database.session() as db:
            seen = campaigns.trial_view(db)
    except DisplayBusy:
        return {"before": None, "after": None}
    if not getattr(seen, "keep", True):
        return {"before": None, "after": None}
    now = {"n_raw": seen["n_raw"], "n_sel": seen["n_sel"]}
    return {"before": now, "after": {"n_raw": now["n_raw"] + runs, "n_sel": now["n_sel"] + new}}


def spec_card(spec: Mapping[str, Any], template: FactoryStrategyVersion | None) -> dict[str, Any]:
    return {"strategy": {"strategy_id": spec.get("strategy_id"), "version": spec.get("version"), "instrument": spec.get("instrument"),
                         "timeframe": spec.get("timeframe"), "mechanism": mechanisms.classify(spec, mechanisms.LATEST)["key"],
                         "hypothesis": spec.get("description"),
                         "template": None if template is None else {"strategy_id": template.strategy_id, "version": template.version_label}},
            "rules": {k: spec.get(k) for k in ("indicators", "entries", "exits", "filters")}, "risk": spec.get("risk")}  # fmt: skip


def propose_test(call: Call, args: TestArgs) -> Any:
    """Everything the approval needs on one card. The version is registered here only inside a transaction that is rolled back."""
    from maq_api.assistant import config
    from maq_api.assistant.tools import DraftArgs, ToolRefused, _feasibility
    from maq_api.factory import registry
    from maq_api.factory.spec import load
    from maq_api.research.ledger_cache import DisplayBusy, heavy_turn
    from maq_api.services import campaign_wizard

    index, defaults = inputs(call.ctx)
    possible = _feasibility(call, DraftArgs(draft_id=args.draft_id))
    if not possible["possible"]:
        raise ToolRefused("not_feasible", "the registered data cannot run this draft: read check_strategy_feasibility")
    with call.ctx.database.session() as db:
        try:
            tasks.check_test_quota(db, config.stored(db)[0], 1)
        except tasks.TaskRefused as error:
            raise ToolRefused(error.code, error.message) from None
        draft = db.get(StrategyDraft, args.draft_id)
        if draft is None:
            raise ToolRefused("unknown_draft", "no draft has this id")
        spec, sha, source, name = dict(draft.spec), draft.spec_sha256, draft.source_version_id, f"{draft.strategy_id} {draft.version_label}"
        twin = same_rules(db, load(spec))
        if twin is not None:
            raise ToolRefused("same_rules", f"these rules are already registered as {twin}: a copy is not a new test")
        origin, new = _brief_of(db, args.draft_id)
        template = db.get(FactoryStrategyVersion, source) if source else None
        card = spec_card(spec, template)
    try:
        with heavy_turn(), call.ctx.database.session() as db:
            failed, found = known_to_fail(db, spec, source) if source else None, diversity(db, spec)
    except DisplayBusy:
        raise ToolRefused("busy", "the research record is being computed: try again in a minute") from None
    if failed is not None:
        raise ToolRefused("repeats_a_failure", failed)
    body = test_body(name, [sha], args.reason, defaults)
    with call.ctx.database.session() as db:
        try:
            registry.register_spec(db, spec, "generated:assistant:0", call.actor)
            accepted(campaign_wizard.validate(db, call.actor or "operator", body, suggest=False, index=index))
        except registry.RegistryError as error:
            raise ToolRefused("registration_refused", str(error)[:300]) from None
        finally:
            db.rollback()
    counted = trials(call, 1, body["limits"]["max_backtests"])
    with call.ctx.database.session() as db:
        return tasks.prepare(
            db, call, "register_and_test", f"Register and test {name}",
            f"Registers {name} as an immutable version and runs {body['limits']['max_backtests']} backtests. One counted trial. No AI cost, no trading.",
            {**body, "draft_id": args.draft_id, "spec_sha256": sha, "hypothesis": hypothesis(spec), "recommendation_id": origin,
             "card": {**card, "plan": plan(body, defaults), "trials": counted, "diversity": found, "evidence": {**first_of(spec), "new_information": new, "reason": args.reason},
                      "feasibility": {"possible": True, "stages": possible["stages"]}}})  # fmt: skip


def first_of(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The same three lines for a draft, whoever wrote it: the style is read from its own time limit."""
    from maq_api.research import styles

    style = "scalping" if not styles.spec_problems("scalping", spec) else "not scalping"
    return evidence_first(style, str(spec.get("instrument")), str(spec.get("timeframe")), mechanisms.classify(spec, mechanisms.LATEST)["core"])


def hypothesis(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Recorded with the registration, before any evidence. A relative prediction: it never becomes a criterion of its own."""
    return {"title": f"{spec.get('strategy_id')} {spec.get('version')}"[:120], "family": mechanisms.classify(spec, mechanisms.LATEST)["key"][:64],
            "mechanism": str(spec.get("description"))[:2000], "source": "campaign_ai",
            "prediction": {"metric": "summary.expectancy", "direction": "increase", "size": 0.0},
            "falsification": "The development stage of its registered test does not pass: no positive result after costs, or none beyond random "
                             "entries with the same holding time."}  # fmt: skip


def _brief_of(db: Session, draft_id: str) -> tuple[str | None, str | None]:
    """The recommendation a draft comes from, and what its brief said is new."""
    from maq_api.db.models import AssistantTask as T

    row = db.scalar(select(T).where(T.kind == tasks.BRIEF, T.result["draft_id"].as_string() == draft_id).limit(1))
    return (None, None) if row is None else (row.params.get("recommendation_id"), (row.params["card"].get("evidence") or {}).get("new_information"))


def brief_result(ctx: Any, draft_id: str, explanation: str, compare: bool = True) -> dict[str, Any]:
    """After the session: the draft as the operator sees it. Nothing of this goes back into a session. While the api stops
    (``compare`` false) the slow comparison is left out."""
    from maq_api.assistant.tools import Call, DraftArgs, ToolRefused, _feasibility
    from maq_api.research.ledger_cache import DisplayBusy, heavy_turn

    with ctx.database.session() as db:
        draft = db.get(StrategyDraft, draft_id)
        assert draft is not None
        spec = dict(draft.spec)
        template = db.get(FactoryStrategyVersion, draft.source_version_id) if draft.source_version_id else None
        card = spec_card(spec, template)
    found = _feasibility(Call(ctx, "research", None, None), DraftArgs(draft_id=draft_id))
    card["feasibility"] = {"possible": found["possible"], "stages": found["stages"]}
    card["diversity"] = {"level": "not_checked", "same_mechanism": None, "records": []}
    try:
        if compare:
            with heavy_turn(), ctx.database.session() as db:
                card["diversity"] = diversity(db, spec)
    except (DisplayBusy, ToolRefused):  # the test's own check runs again before an approval
        pass
    return {"draft_id": draft_id, "strategy": card["strategy"]["strategy_id"], "explanation": explanation[:4000], "card": card}
