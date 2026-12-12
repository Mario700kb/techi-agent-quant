"""F4 (wave 4 fusion plan): the operator actions inbox ``techi-operator-actions/1``, derived on read.

ONE list of every pending operator gate, built from records that already exist; nothing here stores, starts,
approves, enrolls or lifts anything (``executable`` is always False). Each action names its gate (the keys of
``research.lifecycle_policy.GATES``, read generically so a gate added there appears here, plus ``ea_control``), a
coded title, the target entity, the dashboard page that performs it and whether that page needs a fresh
re-authentication.

Sources (one request session, bounded reads; never ``campaigns.summary``):

* research campaigns: drafts (operator_start: start), paused (operator_start: resume) and, for finished campaigns
  that no later campaign continues, recovers or resumes, the gates the orchestrator recorded as waiting
  (``lifecycle_settled`` events: operator_recovery, dataset_admission, operator_ai_budget, any other policy gate) or,
  for a campaign without the automatic lifecycle, an incomplete evaluation (operator_recovery: review);
* promotion approval requests without a decision (promotion_approval);
* trading activation: versions in ``qualified_paper_eligible`` that no active ``qualified_paper`` EA assignment runs,
  and versions eligible for exploratory PAPER (recorded at campaign completion) without an enrollment;
* native evidence (only when the policy has a ``native_evidence`` gate and ``research.native`` offers ``accepted``):
  versions on the EA / DEMO path without accepted native evidence;
* EA control (read only, ``ea.service``): EMERGENCY STOPPED portfolios and running / paused portfolios whose EA
  heartbeat is stale or missing.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import (
    ConfigVersion,
    EaAssignment,
    EaPortfolio,
    FactoryStrategyVersion,
    StrategyApprovalDecision,
    StrategyApprovalRequest,
    StrategyLifecycleEvent,
)

log = logging.getLogger(__name__)

FORMAT: Final = "techi-operator-actions/1"
EA_GATE: Final = "ea_control"
EA_GATE_TEXT: Final = ("EA PAPER control: an emergency stop or a stale EA heartbeat needs the operator in the Trading "
                       "Control Center; never resolved automatically.")  # fmt: skip
MAX_CAMPAIGN_KEYS: Final = (
    1000  # newest non-cancelled campaign documents read as a small projection
)
MAX_CAMPAIGNS: Final = (
    200  # of those, campaigns whose events / outcome are read (the most recent keys first)
)
MAX_ROWS: Final = 100  # approvals, versions and portfolios per source
FINISHED: Final = ("completed", "stopped_limit")
#: info = optional (an optional continuation, the review of a legacy campaign): listed, never in the badge ``count``
SEVERITY_ORDER: Final = {"critical": 0, "warning": 1, "action": 2, "info": 3, "blocked": 4}
NOT_COUNTED: Final = ("info", "blocked")
#: gates the dashboard cannot resolve: a host command does (the actions page says so)
HOST_GATES: Final = frozenset({"dataset_admission", "protected_validation", "native_evidence"})
PAPER_ELIGIBLE: Final = "qualified_paper_eligible"
NATIVE_GATE: Final = "native_evidence"
NATIVE_STATES: Final = ("qualified_paper_eligible", "paper_active", "paper_completed")

Action = dict[str, Any]


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    return str(value) if value else None


def _action(gate: str, kind: str, target: tuple[str, str, str | None], link: str, code: str, *,
            reauth: bool, since: Any, severity: str = "action", detail: str | None = None,
            performed_by: str = "dashboard", blocked: str | None = None, **params: messages.Param) -> Action:  # fmt: skip
    text, ref = messages.coded(code, **params)
    blocked_text, blocked_ref = messages.coded(blocked) if blocked else (None, None)
    return {"id": f"{gate}:{target[0]}:{target[1]}:{kind}", "gate": gate, "kind": kind,
            "severity": "blocked" if blocked else severity, "title": text, "title_msg": ref,
            "detail": detail, "target": {"type": target[0], "id": target[1], "label": target[2]},
            "link": link, "reauth_required": reauth, "performed_by": performed_by, "executable": False,
            "blocked": blocked_text, "blocked_msg": blocked_ref, "since": _iso(since)}  # fmt: skip


# ---------------------------------------------------------------------------- research campaigns
def _latest(kind: str) -> Any:
    return (select(ConfigVersion.doc_key, func.max(ConfigVersion.version).label("v"))
            .where(ConfigVersion.kind == kind).group_by(ConfigVersion.doc_key).subquery())  # fmt: skip


def _latest_rows(session: Session, kind: str, *columns: Any, keys: Iterable[str] | None = None,
                 where: Any = None, limit: int | None = None) -> list[Any]:  # fmt: skip
    """Only the LATEST version of each document of ``kind`` (one query; never every version), newest key first
    (numeric for ``rc-NNNN``: a longer key is a later one), as a projection of ``columns``."""
    latest = _latest(kind)
    query = (
        select(ConfigVersion.doc_key, *columns)
        .join(
            latest,
            and_(ConfigVersion.doc_key == latest.c.doc_key, ConfigVersion.version == latest.c.v),
        )
        .where(ConfigVersion.kind == kind)
        .order_by(func.length(ConfigVersion.doc_key).desc(), ConfigVersion.doc_key.desc())
    )
    if keys is not None:
        query = query.where(ConfigVersion.doc_key.in_(list(keys)))
    if where is not None:
        query = query.where(where)
    if limit is not None:
        query = query.limit(limit)
    return list(session.execute(query).all())


def key_order(key: str) -> tuple[int, str]:
    """Campaign keys in numeric order (``rc-10000`` after ``rc-9999``)."""
    found = re.search(r"(\d+)$", key)
    return (int(found.group(1)) if found else -1, key)


def _campaign_link(key: str) -> str:
    return f"/research?campaign={key}"


def campaign_actions(session: Session, truncated: dict[str, bool]) -> tuple[list[Action], dict[str, list[dict[str, Any]]]]:  # fmt: skip
    """(actions, exploratory eligibility per campaign key). Bounded reads:

    1. one projection of the newest ``MAX_CAMPAIGN_KEYS`` non-cancelled latest campaign documents (status, name,
       automatic opt-in, recorded evaluation, the parent links, the recorded exploratory eligibility): drafts and
       paused campaigns need nothing more (their latest version is when they became draft / paused);
    2. for at most ``MAX_CAMPAIGNS`` finished campaigns that no later campaign continues, recovers or resumes: only
       the ``events`` (automatic lifecycle: the recorded waits) or ``outcome`` + ``ai`` (a legacy campaign whose
       recorded evaluation is not complete), never the whole document."""
    from maq_api.research import campaigns, lifecycle_policy

    c = ConfigVersion.content
    status_col = c["status"].as_string()
    light = _latest_rows(
        session, campaigns.KIND, ConfigVersion.created_at, status_col, c["name"].as_string(),
        c[("lifecycle", "automatic")].as_boolean(), c[("lifecycle", "policy")].as_string(),
        c[("outcome", "evaluation")].as_string(), c["outcome"].is_not(None),
        c[("continuation", "of")].as_string(), c[("recovery", "of")].as_string(),
        c[("robustness", "substitution", "of")].as_string(), c[("outcome", "exploratory_paper")],
        where=status_col != "cancelled", limit=MAX_CAMPAIGN_KEYS + 1,
    )  # fmt: skip
    truncated["campaigns"] = len(light) > MAX_CAMPAIGN_KEYS
    light = light[:MAX_CAMPAIGN_KEYS]
    superseded = {parent for row in light for parent in row[8:11] if parent}
    eligible: dict[str, list[dict[str, Any]]] = {}
    out: list[Action] = []
    automatic: list[str] = []
    legacy: list[str] = []
    names: dict[str, tuple[str, Any]] = {}
    for key, created, status, name, auto, policy, evaluation, has_outcome, *_links, paper in light:
        key, label = str(key), str(name or key)
        if isinstance(paper, list):
            found = [dict(p) for p in paper if isinstance(p, Mapping) and p.get("eligible")]
            if found:
                eligible[key] = found
        target, link = ("campaign", key, label), _campaign_link(key)
        if status == "draft":
            out.append(_action("operator_start", "campaign_start", target, link, "operator_actions.campaign_start",
                               reauth=True, since=created, campaign=label))  # fmt: skip
        elif status == "paused":
            out.append(_action("operator_start", "campaign_resume", target, link, "operator_actions.campaign_resume",
                               reauth=True, since=created, campaign=label))  # fmt: skip
        elif status in FINISHED and key not in superseded:
            names[key] = (label, created)
            if auto is True and policy == lifecycle_policy.FORMAT:
                automatic.append(key)
            elif has_outcome and evaluation != "complete":
                legacy.append(key)
    wanted = sorted([*automatic, *legacy], key=key_order, reverse=True)
    truncated["campaign_details"] = len(wanted) > MAX_CAMPAIGNS
    wanted_set = set(wanted[:MAX_CAMPAIGNS])
    gates = lifecycle_policy.GATES
    auto_keys = [k for k in automatic if k in wanted_set]
    for key, events, outcome in (
        _latest_rows(session, campaigns.KIND, c["events"], c["outcome"], keys=auto_keys) if auto_keys else []
    ):
        label, _created = names[str(key)]
        target, link = ("campaign", str(key), label), _campaign_link(str(key))
        settled = next((e for e in reversed(events or [])
                        if isinstance(e, Mapping) and e.get("event") == lifecycle_policy.SETTLED), None)  # fmt: skip
        if settled is None:
            continue
        # v03.14.1: an outcome that records its evaluations without one evaluated version has nothing to continue
        # (an outcome without the key keeps the earlier behaviour)
        evals = outcome.get("evaluations") if isinstance(outcome, Mapping) else None
        evaluated = evals is None or any(campaigns.run_merit(evals, v) is not None for v in evals)
        for w in settled.get("waiting") or []:
            gate = str(w.get("gate") or "")
            if gate == "operator_ai_budget" and not evaluated:
                continue  # v03.14.1 (rc-0035): nothing to continue without an evaluated version (record unchanged)
            if gate in gates:
                out.append(_wait(gate, str(w.get("step") or ""), target, link, label, settled, w))
    legacy_keys = [k for k in legacy if k in wanted_set]
    rows = (
        _latest_rows(session, campaigns.KIND, c["outcome"], c["ai"], keys=legacy_keys)
        if legacy_keys
        else []
    )
    for key, outcome, ai in rows:
        label, created = names[str(key)]
        content = {"outcome": outcome, "ai": ai or []}
        failures = campaigns.ai_failures(session, content) if ai else None
        view = campaigns.outcome_view(outcome, "completed", failures, ai or [])
        if view is not None and view.get("evaluation") not in (None, "complete"):
            # optional: a campaign without the automatic lifecycle is never recovered for the operator; listed, not
            # counted (it would otherwise wait forever)
            out.append(_action("operator_recovery", "campaign_review", ("campaign", str(key), label),
                               _campaign_link(str(key)), "operator_actions.campaign_review", reauth=True,
                               since=created, severity="info", campaign=label))  # fmt: skip
    return out, eligible


def _wait(gate: str, step: str, target: tuple[str, str, str | None], link: str, name: str,
          settled: Mapping[str, Any], wait: Mapping[str, Any]) -> Action:  # fmt: skip
    """One gate the orchestrator recorded as waiting (stored detail shown as written)."""
    common: dict[str, Any] = {"reauth": True, "since": settled.get("at"), "detail": wait.get("detail"),
                              "performed_by": "host_command" if gate in HOST_GATES else "dashboard"}  # fmt: skip
    if gate == "operator_recovery":
        return _action(gate, "campaign_recovery", target, link, "operator_actions.campaign_recovery",
                       campaign=name, **common)  # fmt: skip
    if gate == "dataset_admission":  # datasets are registered by the operator's host command only
        return _action(gate, "campaign_dataset", target, link, "operator_actions.campaign_dataset",
                       campaign=name, **common)  # fmt: skip
    if (
        gate == "operator_ai_budget"
    ):  # a continuation is optional: it never blocks progress (not in the count)
        return _action(gate, "campaign_continuation", target, link, "operator_actions.campaign_continuation",
                       severity="info", campaign=name, **common)  # fmt: skip
    return _action(gate, f"campaign_{step or 'gate'}", target, link, "operator_actions.campaign_gate",
                   campaign=name, step=step or "-", gate_name=gate, **common)  # fmt: skip


# ---------------------------------------------------------------------------- promotion approvals
def _capped(rows: list[Any], truncated: dict[str, bool], name: str) -> list[Any]:
    """Rows read with ``limit(MAX_ROWS + 1)``: the first ``MAX_ROWS``, and whether the source was cut."""
    truncated[name] = truncated.get(name, False) or len(rows) > MAX_ROWS
    return rows[:MAX_ROWS]


def approval_actions(
    session: Session, truncated: dict[str, bool], *, promotion_enabled: bool
) -> list[Action]:
    rows = session.execute(
        select(StrategyApprovalRequest, FactoryStrategyVersion.strategy_id, FactoryStrategyVersion.version_label)
        .outerjoin(StrategyApprovalDecision, StrategyApprovalDecision.request_id == StrategyApprovalRequest.id)
        .outerjoin(FactoryStrategyVersion, FactoryStrategyVersion.id == StrategyApprovalRequest.strategy_version_id)
        .where(StrategyApprovalDecision.id.is_(None))
        .order_by(StrategyApprovalRequest.id.desc()).limit(MAX_ROWS + 1)
    ).all()  # fmt: skip
    out = []
    for req, strategy, label in _capped(list(rows), truncated, "approvals"):
        version = req.strategy_version_id
        out.append(_action(
            "promotion_approval", "approval_decision", ("approval_request", str(req.id), f"{strategy or version[:12]}"),
            f"/strategies?tab=manager&version={version}", "operator_actions.approval_pending", reauth=True,
            since=req.created_at, request=req.id, action=req.action, strategy=strategy or version[:12],
            version=label or "-",
            blocked=None if promotion_enabled else "operator_actions.blocked_promotion_disabled",
        ))  # fmt: skip
    return out


# ---------------------------------------------------------------------------- trading activation
def _versions_in(session: Session, states: Iterable[str], truncated: dict[str, bool], name: str
                 ) -> list[tuple[str, str | None, str | None, Any]]:  # fmt: skip
    """Versions whose LATEST recorded lifecycle event entered one of ``states`` (candidates; the caller confirms the
    effective state through the lifecycle interface)."""
    last = (select(StrategyLifecycleEvent.strategy_version_id, func.max(StrategyLifecycleEvent.id).label("i"))
            .group_by(StrategyLifecycleEvent.strategy_version_id).subquery())  # fmt: skip
    rows = session.execute(
        select(StrategyLifecycleEvent.strategy_version_id, FactoryStrategyVersion.strategy_id,
               FactoryStrategyVersion.version_label, StrategyLifecycleEvent.created_at)
        .join(last, StrategyLifecycleEvent.id == last.c.i)
        .outerjoin(FactoryStrategyVersion, FactoryStrategyVersion.id == StrategyLifecycleEvent.strategy_version_id)
        .where(StrategyLifecycleEvent.to_state.in_(list(states)))
        .order_by(StrategyLifecycleEvent.id.desc()).limit(MAX_ROWS + 1)
    ).all()  # fmt: skip
    return [(str(r[0]), r[1], r[2], r[3]) for r in _capped(list(rows), truncated, name)]


def trading_activation_actions(session: Session, eligible: Mapping[str, list[dict[str, Any]]],
                               truncated: dict[str, bool]) -> list[Action]:  # fmt: skip
    from maq_api.ea.lifecycle import lifecycle_state
    from maq_api.research import exploratory_paper as xp

    out: list[Action] = []
    running = set(session.scalars(select(EaAssignment.strategy_version_id).where(
        EaAssignment.status == "active", EaAssignment.mode == "qualified_paper")))  # fmt: skip
    for version, strategy, label, since in _versions_in(
        session, (PAPER_ELIGIBLE,), truncated, "paper_versions"
    ):
        if version in running or lifecycle_state(session, version) != PAPER_ELIGIBLE:
            continue
        out.append(_action("trading_activation", "paper_enrolment", ("strategy_version", version, strategy),
                           "/control", "operator_actions.paper_not_enrolled", reauth=True, since=since,
                           strategy=strategy or version[:12], version=label or "-"))  # fmt: skip
    if eligible:
        enrolled = {str(r[1]) for r in _latest_rows(
            session, xp.KIND, ConfigVersion.content["strategy_version"].as_string(),
            ConfigVersion.content["status"].as_string()) if r[2] in ("active", "suspended")}  # fmt: skip
        blocked = (
            None
            if xp.EXPLORATORY_PAPER_RELEASED
            else "operator_actions.blocked_exploratory_unreleased"
        )
        seen: set[str] = set()
        for key in sorted(eligible, key=key_order, reverse=True):
            for entry in eligible[key]:
                version = str(entry.get("strategy_version") or "")
                if not version or version in enrolled or version in seen:
                    continue
                seen.add(version)
                out.append(_action("trading_activation", "exploratory_enrolment",
                                   ("strategy_version", version, version[:12]), _campaign_link(key),
                                   "operator_actions.exploratory_not_enrolled", reauth=True, since=None,
                                   blocked=blocked, version=version[:12], campaign=key))  # fmt: skip
    return out


# ---------------------------------------------------------------------------- native evidence (generic)
def _native_accepted() -> Callable[..., Any] | None:
    from maq_api.research import lifecycle_policy

    if NATIVE_GATE not in lifecycle_policy.GATES:
        return None
    try:
        from maq_api.research import native
    except ImportError:
        return None
    found = getattr(native, "accepted", None)
    return found if callable(found) else None


def _is_accepted(result: Any) -> bool:
    if isinstance(result, bool):
        return result
    if isinstance(result, str):
        return result == "accepted"
    if isinstance(result, Mapping):
        return result.get("accepted") is True or "accepted" in (
            result.get("status"),
            result.get("state"),
        )
    return False


def native_actions(session: Session, truncated: dict[str, bool]) -> list[Action] | None:
    """``None`` while the policy has no ``native_evidence`` gate (or ``research.native`` no ``accepted``)."""
    accepted = _native_accepted()
    if accepted is None:
        return None
    pending_demo = {str(v) for v in session.scalars(
        select(StrategyApprovalRequest.strategy_version_id)
        .outerjoin(StrategyApprovalDecision, StrategyApprovalDecision.request_id == StrategyApprovalRequest.id)
        .where(StrategyApprovalDecision.id.is_(None), StrategyApprovalRequest.action == "mark_demo_eligible")
        .limit(MAX_ROWS))}  # fmt: skip
    candidates = {
        v[0]: v for v in _versions_in(session, NATIVE_STATES, truncated, "native_versions")
    }
    for version in pending_demo - set(candidates):
        row = session.get(FactoryStrategyVersion, version)
        candidates[version] = (
            version,
            row.strategy_id if row else None,
            row.version_label if row else None,
            None,
        )
    out: list[Action] = []
    for version, strategy, label, since in candidates.values():
        reason: str | None = None
        try:
            result = accepted(session, version)
            ok = _is_accepted(result)
            reason = (
                str(result.get("reason"))
                if isinstance(result, Mapping) and result.get("reason")
                else None
            )
        except (
            Exception
        ):  # an unreadable acceptance is never accepted (fail closed: the reminder stays)
            log.warning(
                "native acceptance unreadable",
                extra={"event": "operator_actions_native_unreadable"},
            )
            ok, reason = False, "unreadable"
        if not ok:
            out.append(_action(NATIVE_GATE, "native_acceptance", ("strategy_version", version, strategy),
                               f"/strategies?tab=manager&version={version}", "operator_actions.native_evidence",
                               reauth=True, since=since, performed_by="host_command", detail=reason,
                               strategy=strategy or version[:12], version=label or "-"))  # fmt: skip
    return out


# ---------------------------------------------------------------------------- EA control (read only)
def ea_actions(
    session: Session, latest: Mapping[str, Any], now: datetime, truncated: dict[str, bool]
) -> list[Action]:
    from maq_api.ea import service

    out: list[Action] = []
    rows = list(session.scalars(select(EaPortfolio).order_by(EaPortfolio.id).limit(MAX_ROWS + 1)))
    for row in _capped(rows, truncated, "ea_portfolios"):
        if service.archive_event(session, row.id) is not None:
            continue
        control = service.control_state(session, row.id, now)
        view = service.ea_view(latest.get(row.id), now)
        reported = (
            (view.get("status") or {}).get("state")
            if isinstance(view.get("status"), Mapping)
            else None
        )
        target = ("ea_portfolio", row.id, row.name)
        last = (control.get("last_action") or {}).get("created_at")
        if control["state"] == "emergency_stopped" or reported == "emergency_stopped":
            out.append(_action(EA_GATE, "ea_emergency_stopped", target, "/control",
                               "operator_actions.ea_emergency_stopped", reauth=True, since=last,
                               severity="critical", portfolio=row.name))  # fmt: skip
        elif control["state"] in ("running", "paused") and view.get("health") != "ok":
            # pause / stop reduce risk and need no reauth; a restart is a new start (reauth) on that page
            out.append(_action(EA_GATE, "ea_heartbeat_stale", target, "/control",
                               "operator_actions.ea_heartbeat_stale", reauth=False,
                               since=view.get("received_at") or last, severity="warning", portfolio=row.name,
                               state=str(control["state"]), health=str(view.get("health"))))  # fmt: skip
    return out


# ---------------------------------------------------------------------------- the inbox
def collect(session: Session, *, ea_latest: Mapping[str, Any], promotion_enabled: bool,
            now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    """Every pending operator action (read only). A source that fails is reported in ``sources`` (its savepoint is
    rolled back) and never hides the others."""
    from maq_api.research import lifecycle_policy

    now = now or datetime.now(UTC)
    actions: list[Action] = []
    sources: dict[str, str] = {}
    truncated: dict[str, bool] = {}
    eligible: dict[str, list[dict[str, Any]]] = {}

    def run(name: str, fn: Callable[[], list[Action] | None]) -> None:
        try:
            with session.begin_nested():
                found = fn()
        except Exception:
            log.exception("operator actions: source failed", extra={"event": "operator_actions_source_failed",
                                                                    "source": name})  # fmt: skip
            sources[name] = "error"
            return
        sources[name] = "unavailable" if found is None else "ok"
        actions.extend(found or [])

    def campaigns_source() -> list[Action]:
        nonlocal eligible
        found, eligible = campaign_actions(session, truncated)
        return found

    run("campaigns", campaigns_source)
    run(
        "approvals",
        lambda: approval_actions(session, truncated, promotion_enabled=promotion_enabled),
    )
    run("trading_activation", lambda: trading_activation_actions(session, eligible, truncated))
    run("native_evidence", lambda: native_actions(session, truncated))
    run("ea_control", lambda: ea_actions(session, dict(ea_latest), now, truncated))

    unique: dict[str, Action] = {}
    for a in actions:  # "exactly once": one entry per gate, target and kind
        unique.setdefault(a["id"], a)
    ordered = sorted(unique.values(), key=lambda a: (SEVERITY_ORDER.get(a["severity"], 9), a["since"] or "~",
                                                     a["id"]))  # fmt: skip
    descriptions = {**lifecycle_policy.GATES, EA_GATE: EA_GATE_TEXT}
    counts: dict[str, int] = {}
    optional: dict[str, int] = {}
    for a in ordered:
        if a["severity"] not in NOT_COUNTED:
            counts[a["gate"]] = counts.get(a["gate"], 0) + 1
        elif a["severity"] == "info":
            optional[a["gate"]] = optional.get(a["gate"], 0) + 1
    notice, notice_msg = messages.coded("operator_actions.notice")
    blocked = sum(1 for a in ordered if a["severity"] == "blocked")
    cut = sorted(name for name, was in truncated.items() if was)
    # ``count`` (the navigation badge) = only the actions that block progress: never blocked or optional (info) ones
    return {"format": FORMAT, "generated_at": now.isoformat(),
            "count": sum(1 for a in ordered if a["severity"] not in NOT_COUNTED), "blocked_count": blocked,
            "optional_count": sum(optional.values()), "actions": ordered,
            "gates": [{"id": g, "description": d, "count": counts.get(g, 0), "optional": optional.get(g, 0)}
                      for g, d in descriptions.items()],
            "sources": sources, "truncated": bool(cut), "truncated_sources": cut,
            "notice": notice, "notice_msg": notice_msg}  # fmt: skip
