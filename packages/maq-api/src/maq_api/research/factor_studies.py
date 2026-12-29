"""AD-05 / AD-06: market factor studies (``techi-factor-study/1``, catalog ``techi-fs1/1``) in the Research Laboratory.

A study is a versioned document (kind ``research_factor_study``, append-only versions). The operator CREATES it (draft:
the frozen protocol, the D spans with their registered MT5 datasets and cost scenarios, the trial budget, the sealed
protocol hash) and STARTS it; from then on the research worker's lifecycle tick writes one factor batch per span to the
input store, submits one sandboxed screening job (``purpose: factor_study``) per span, and, once every job has ended,
records the rows and the frozen FS-1 classification (``research_engine.factors.classify``, imported in the worker only).

Governance:
* every (factor, horizon, span) look of a STARTED study is one selection unit in N_sel and one execution in N_raw
  (``trial_ledger``), counted from the start (before any result exists), never reset;
* the catalog techi-fs1/1 has ONE budget, ``NSEL_CAP`` = 72 looks over all its studies (AD-05);
* D data only (``spans``), the broker's own MT5 exports only (third-party feeds wait for their usage rights);
* results are exploratory: never evidence, a gate, a strategy, a lifecycle state or a generator input (firewall);
  nothing here creates a campaign or converts a factor into a strategy (the operator decides, by hand).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.permissions import Permission
from maq_api.services import config_versions as cv

KIND: Final = "research_factor_study"
FORMAT: Final = "techi-factor-study/1"
BATCH_FORMAT: Final = "techi-factor-batch/1"
CATALOG: Final = "techi-fs1/1"
#: the engine's catalog identity (``research_engine.factors.catalog_sha256()``; pinned by a test: a code change of the
#: factor module is a new identity and needs a reviewed update here, never a silent one)
CATALOG_SHA256: Final = "0f7efb81c868f27dd8bcaba15a5af2d5cda3cbab4f89e9ddbf50c636bc0f39e3"
FACTORS: Final = ("F01_long_drift", "F02_london_orb_break", "F03_london_failed_break", "F04_prev_session_sweep",
                  "F05_asia_sweep", "F06_compression_breakout", "F07_shock_reversion", "F08_trend_pullback",
                  "F09_trend_exhaustion", "F10_london_to_ny", "F11_asia_position", "F12_trend_cross_control")  # fmt: skip
#: the mechanism of each factor (``research_engine.factors.FACTORS``; pinned by a test)
MECHANISMS: Final[dict[str, str]] = {
    "F01_long_drift": "context: gold drift at active hours (no time control)",
    "F02_london_orb_break": "session breakout",
    "F03_london_failed_break": "failed breakout",
    "F04_prev_session_sweep": "liquidity sweep and reclaim (previous session high/low)",
    "F05_asia_sweep": "liquidity sweep and reclaim (Asia range)",
    "F06_compression_breakout": "volatility compression then expansion",
    "F07_shock_reversion": "mean reversion after a shock bar",
    "F08_trend_pullback": "trend continuation after a pullback",
    "F09_trend_exhaustion": "trend exhaustion",
    "F10_london_to_ny": "intraday session momentum London -> New York",
    "F11_asia_position": "session context: position in the Asia range",
    "F12_trend_cross_control": "NEGATIVE CONTROL: the factory's trend-cross family",
}  # fmt: skip
HORIZONS: Final = (1, 4, 8)
#: the frozen FS-1 protocol (``research_engine.factors.PROTOCOL_DEFAULTS``; pinned by a test)
PROTOCOL: Final[dict[str, Any]] = {
    "catalog": CATALOG, "timeframe": "H1", "horizons": list(HORIZONS), "atr": 14,
    "bootstrap": {"draws": 2000, "block_sessions": 5, "seed": 20261214, "ci": 0.95, "min_blocks": 20},
    "folds": 4, "min_n_eff": 100, "bh_q": 0.10, "nominal_alpha": 0.05,
    "p_value": "max(day-block bootstrap p, day-cluster-robust normal p with the lag-1 inflation (1 + rho) / (1 - rho), "
               "rho >= 0); fewer than min_blocks blocks holding events: p = 1 (insufficient)",
    "control": "same London hour and minute, non-event bars of at least 30 days, same side, with the control's own error; "
               "a one-sided event of every day at its time: the rest of the same day; neither: p = 1",
    "primary_endpoint": "mean edge_h > 0 (one-sided), day-block bootstrap",
    "promising_rule": "BH(q) discovery AND edge CI low > 0 AND net(combined_stress) mean > 0 AND >= 3/4 folds "
                      "positive AND n_eff >= min_n_eff, in BOTH D spans, for at least one horizon",
}  # fmt: skip
NSEL_CAP: Final = 72
SCREEN_SECONDS: Final = 840
STATUSES: Final = ("draft", "running", "finished", "cancelled")
COUNTED: Final = frozenset({"running", "finished"})


def counted(content: Mapping[str, Any]) -> bool:
    """A study counts from its start, for good: running, finished, or cancelled AFTER it started (never excluded)."""
    return content["status"] in COUNTED or (content["status"] == "cancelled" and bool(content.get("started_at")))
NOTICE: Final = ("exploratory development-data screening: never evidence, a gate, a qualification, a strategy or a "
                 "generator input; a promising factor needs a separately approved, pre-registered hypothesis")  # fmt: skip


class FactorStudyError(cv.VersionError):
    pass


def _refuse(code: str, message: str, field: str | None = None, status: int = 422) -> FactorStudyError:
    return FactorStudyError(status, code, message, field)


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def looks(content: Mapping[str, Any]) -> int:
    """The selection units of one study: every (factor, horizon, span) the frozen protocol reads."""
    return len(FACTORS) * len(content["protocol"]["horizons"]) * len(content["spans"])


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("format") != FORMAT or content.get("catalog") != CATALOG:
        raise _refuse("invalid_study", f"format {FORMAT} with catalog {CATALOG}")
    if content.get("status") not in STATUSES:
        raise _refuse("invalid_study", "unknown status")
    if content.get("protocol") != PROTOCOL or content.get("catalog_sha256") != CATALOG_SHA256:
        raise _refuse("protocol_changed", "the frozen FS-1 protocol and catalog identity are fixed")
    return dict(content)


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Market factor studies",
                               permission=Permission.OPERATE))  # fmt: skip


# ---------------------------------------------------------------------------- reads
def latest(session: Session, key: str) -> tuple[int, dict[str, Any]]:
    version = cv.latest_version(session, KIND, key)
    if version == 0:
        raise _refuse("unknown_study", f"no factor study {key}", status=404)
    return version, dict(cv.get_version(session, KIND, key, version).content)


def studies(session: Session) -> list[dict[str, Any]]:
    out = []
    for d in cv.documents(session, KIND):
        out.append({**cv.get_version(session, KIND, d["key"], d["latest_version"]).content, "key": d["key"]})
    return out


def budget(session: Session) -> dict[str, Any]:
    """The FS-1 budget: looks of every started study of the catalog against ``NSEL_CAP``."""
    used = sum(looks(s) for s in studies(session) if counted(s) and s["catalog"] == CATALOG)
    return {"catalog": CATALOG, "cap": NSEL_CAP, "used": used, "left": max(0, NSEL_CAP - used),
            "unit": "one (factor, horizon, span) look = one N_sel unit and one N_raw execution"}  # fmt: skip


def counted_looks(session: Session) -> tuple[int, int]:
    """(N_sel units, N_raw executions) of every started factor study (``trial_ledger``)."""
    n = sum(looks(s) for s in studies(session) if counted(s))
    return n, n


def catalog_view() -> dict[str, Any]:
    return {"catalog": CATALOG, "catalog_sha256": CATALOG_SHA256, "factors": list(FACTORS), "mechanisms": MECHANISMS,
            "horizons": list(HORIZONS), "protocol": PROTOCOL, "cap": NSEL_CAP, "notice": NOTICE}  # fmt: skip


# ---------------------------------------------------------------------------- create / start / cancel
def _check_span(session: Session, span: Mapping[str, Any], index: int) -> dict[str, Any]:
    from maq_api.research import jobs, spans
    from maq_api.services import research_datasets

    field = f"spans.{index}"
    try:
        window = jobs.Window.model_validate(span.get("window"))
        costs = jobs.ScreenCosts.model_validate(span.get("costs"))
    except ValueError as error:
        raise _refuse("invalid_span", f"{field}: window {{start, end}} and costs {{base, combined_stress}}",
                      field) from error  # fmt: skip
    found = spans.classify(window.start, window.end)
    if found["span_class"] != "D" or found["unclassified_part"]:
        raise _refuse("span_refused", f"{field}: a factor study reads D data only, not {found['span_class']}", field)
    dataset = str(span.get("dataset") or "")
    manifest = research_datasets.manifest(session, research_datasets.key_for(dataset)) if len(dataset) == 64 else None
    if manifest is None or manifest.get("sha256") != dataset:
        raise _refuse("unknown_dataset", f"{field}: a registered research dataset (sha256)", field)
    if str(manifest.get("source_kind")) != "mt5_export":
        raise _refuse("source_refused", f"{field}: the broker's own MT5 exports only (usage rights)", field)
    return {"span_id": ",".join(found["spans"]), "dataset": dataset,
            "window": {"start": window.start.isoformat(), "end": window.end.isoformat()},
            "costs": {"base": costs.base, "combined_stress": costs.combined_stress}}  # fmt: skip


def create(session: Session, actor: str | None, body: Mapping[str, Any], *,
           service: str | None = None) -> dict[str, Any]:  # fmt: skip
    """A DRAFT study: the frozen protocol, the checked D spans and the sealed protocol hash (no job, no N yet)."""
    name = str(body.get("name") or "").strip()
    if not (3 <= len(name) <= 120):
        raise _refuse("invalid_name", "name: 3-120 characters", "name")
    raw_spans = body.get("spans")
    if not isinstance(raw_spans, list) or not (1 <= len(raw_spans) <= 2):
        raise _refuse("invalid_spans", "spans: one or two D spans", "spans")
    checked = [_check_span(session, s, i) for i, s in enumerate(raw_spans)]
    if len({c["span_id"] for c in checked}) != len(checked):
        raise _refuse("invalid_spans", "two different D spans (never the same span twice)", "spans")
    content: dict[str, Any] = {"format": FORMAT, "catalog": CATALOG, "catalog_sha256": CATALOG_SHA256, "protocol": PROTOCOL,
               "name": name, "status": "draft", "spans": checked, "jobs": [], "results": None,
               "created_at": datetime.now(UTC).isoformat(), "notice": NOTICE}  # fmt: skip
    content["looks"] = looks(content)
    content["protocol_sha256"] = hashlib.sha256(canonical(
        {k: content[k] for k in ("catalog", "catalog_sha256", "protocol", "spans")})).hexdigest()  # fmt: skip
    b = budget(session)
    if content["looks"] > b["left"]:
        raise _refuse("budget_exceeded", f"{content['looks']} looks > {b['left']} left of the FS-1 cap {NSEL_CAP}")
    key = f"fs-{cv.document_count(session, KIND) + 1:04d}"
    if service:  # MCI: a service identity (created_by NULL + its name; never an operator account)
        content["created_by_service"] = service
    cv.propose(session, actor, KIND, key, content, note=f"factor study created: {name}"[:200], system=bool(service))
    return {"key": key, **content, "budget": b}


def act(session: Session, actor: str | None, key: str, action: str, *, service: str | None = None) -> dict[str, Any]:
    """``start`` (draft -> running: the looks count from now, re-checked against the cap) or ``cancel`` (a draft, or
    a running study whose queued jobs are withdrawn; a started study's looks stay counted)."""
    version, content = latest(session, key)
    if action == "start":
        if content["status"] != "draft":
            raise _refuse("invalid_state", f"start needs a draft (status {content['status']})", status=409)
        b = budget(session)
        if content["looks"] > b["left"]:
            raise _refuse("budget_exceeded", f"{content['looks']} looks > {b['left']} left of the FS-1 cap")
        content.update(status="running", started_at=datetime.now(UTC).isoformat(), started_by=actor)
        if service:
            content["started_by_service"] = service
    elif action == "cancel":
        if content["status"] not in ("draft", "running"):
            raise _refuse("invalid_state", f"cancel needs a draft or running study (status {content['status']})",
                          status=409)  # fmt: skip
        if content["status"] == "running":
            _withdraw(session, content)
        content.update(status="cancelled", cancelled_at=datetime.now(UTC).isoformat())
    else:
        raise _refuse("invalid_action", "action: start or cancel", "action")
    if service and action == "cancel":
        content["cancelled_by_service"] = service
    cv.propose(session, actor, KIND, key, content, base_version=version, note=f"factor study {action}",
               system=bool(service))  # fmt: skip
    return {"key": key, **content}


def _withdraw(session: Session, content: Mapping[str, Any]) -> int:
    """Queued (never leased) jobs of the study end ``failed`` / ``cancelled_by_campaign`` (the campaign rule)."""
    from maq_api.research.campaigns import cancel_queued

    return cancel_queued(session, [j["job"] for j in content.get("jobs") or []])


# ---------------------------------------------------------------------------- the worker tick
def batch_bytes(key: str, content: Mapping[str, Any]) -> bytes:
    return canonical({"format": BATCH_FORMAT, "study": key, "catalog_sha256": content["catalog_sha256"],
                      "protocol": content["protocol"], "protocol_sha256": content["protocol_sha256"]})  # fmt: skip


def tick(session: Session, key: str, *, store: Any, classify: Any) -> list[str]:
    """One idempotent step of a running study (worker only). ``store.ensure_factor_batch(sha, raw)`` writes the
    batch; ``classify(spans_rows, protocol)`` is ``research_engine.factors.classify``. Returns the events."""
    from maq_api.db.models import ResearchJob
    from maq_api.research import jobs

    version, content = latest(session, key)
    if content["status"] != "running":
        return []
    service = bool(content.get("started_by_service"))  # MCI: a service-started study writes as the system
    actor = None if service else str(content.get("started_by") or cv.get_version(session, KIND, key, 1).created_by)
    events: list[str] = []
    if not content.get("jobs"):
        raw = batch_bytes(key, content)
        sha = hashlib.sha256(raw).hexdigest()
        store.ensure_factor_batch(sha, raw)
        submitted = []
        for k, span in enumerate(content["spans"]):
            job = jobs.submit(session, {"format": "techi-research-job/1", "kind": "screen", "batch": sha,
                                        "dataset": span["dataset"], "costs": span["costs"], "window": span["window"],
                                        "purpose": "factor_study", "seed": 20261214 + k,
                                        "limits": {"max_specs": 1, "max_seconds": SCREEN_SECONDS}},
                              operator_id=None)  # fmt: skip
            submitted.append({"span_id": span["span_id"], "job": job.spec_sha256, "job_id": job.id})
        content["jobs"], content["batch"] = submitted, sha
        events.append(f"submitted {len(submitted)}")
        cv.propose(session, actor, KIND, key, content, base_version=version, note="factor study jobs submitted",
                   system=service)  # fmt: skip
        return events
    by_sha = {j.spec_sha256: j for j in session.scalars(
        select(ResearchJob).where(ResearchJob.spec_sha256.in_([j["job"] for j in content["jobs"]])))}  # fmt: skip
    states = {j["job"]: (by_sha[j["job"]].state if j["job"] in by_sha else "missing") for j in content["jobs"]}
    if any(s in ("queued", "leased") for s in states.values()):
        return events
    rows: dict[str, list[dict[str, Any]]] = {}
    spans_out = []
    for j in content["jobs"]:
        ran = by_sha.get(j["job"])
        study = ((ran.result or {}).get("factor_study") if ran is not None and ran.state == "succeeded" else None)
        spans_out.append({"span_id": j["span_id"], "state": states[j["job"]],
                          "h1_bars": (study or {}).get("h1_bars"), "first_bar": (study or {}).get("first_bar"),
                          "last_bar": (study or {}).get("last_bar"),
                          "events_in_window": (study or {}).get("events_in_window"),
                          "engine_sha256": (ran.result or {}).get("engine_sha256") if ran is not None else None,
                          "catalog_sha256": (study or {}).get("catalog_sha256")})  # fmt: skip
        if study is not None and study.get("catalog_sha256") == content["catalog_sha256"]:
            rows[j["span_id"]] = [dict(r) for r in study["rows"]]
    decision = classify(rows, content["protocol"]) if rows else {"factors": {}, "rows_tested": 0}
    content["results"] = {"spans": spans_out, "rows": rows, "classification": decision,
                          "complete": len(rows) == len(content["jobs"]),
                          "recorded_at": datetime.now(UTC).isoformat(), "notice": NOTICE}  # fmt: skip
    content["status"] = "finished"
    cv.propose(session, actor, KIND, key, content, base_version=version, note="factor study finished", system=service)
    events.append("finished")
    return events
