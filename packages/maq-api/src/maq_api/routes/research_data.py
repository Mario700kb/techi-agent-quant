"""A6 historical data infrastructure: datasets, cost profiles and v2 campaign protocols.

Reads (READ):
* ``GET /research/datasets``             the dataset register (provenance, coverage, quality, classification proposal)
* ``GET /research/datasets/{key}``       one ``techi-dataset/1`` manifest
* ``GET /research/acquisition``          third-party tick acquisition: source evaluation, partitions, import status,
                                          storage estimate (reads the acquisition store only; the API never downloads)
* ``GET /research/cost-profiles``        the ``techi-cost-profile/3`` register and the standard stress scenarios
* ``GET /research/protocols``            v2 campaign protocol drafts and the first-draft skeleton (never executed)
Writes (CONFIGURE + reauth; immutable versions):
* ``POST /research/cost-profiles``       register a cost profile (observed / modeled / unavailable, enforced)
* ``POST /research/protocols``           store a ``techi-prereg/2`` draft (blockers listed; never executable here)
AD-05 / AD-06 market factor studies (``techi-factor-study/1``; FS-1 catalog ``techi-fs1/1``):
* ``GET /research/factor-studies``       the catalog, the frozen protocol, the trial budget, eligible D datasets, studies
* ``GET /research/factor-studies/{key}`` one study (spans, jobs, rows, frozen classification)
* ``POST /research/factor-studies``      a DRAFT study (CONFIGURE + reauth; checked D spans, sealed protocol hash)
* ``POST /research/factor-studies/{key}/actions``  start / cancel (OPERATE + reauth; the looks count from the start)
* ``GET /research/confirmatory``           G4-C ledger (N_conf, families, alpha spent, burned windows) and claims
* ``POST /research/confirmatory``          a DRAFT confirmatory claim (CONFIGURE + reauth)
* ``POST /research/confirmatory/{key}/actions``  register / approve (FRESH password + TOTP) / cancel; never a look
* ``POST /research/confirmatory/activation``      the operator's G4-C activation (FRESH password + TOTP) / deactivation
* ``GET /research/confirmatory/frozen``             v03.21.2: the frozen claim bodies this release can execute (draft import)
* ``GET /research/confirmatory/{key}/look-preflight``  every check of the one-time look, the identities to confirm
* ``POST /research/confirmatory/{key}/look``        the ONE-TIME look (FRESH password + TOTP, identities echoed): consumes
  the claim atomically; the research worker runs the frozen protocol in the isolated sandbox and records the outcome
* ``GET /research/confirmatory/{key}/report``       the sealed claim and the verified result file of a recorded look

Datasets are registered by the HOST command ``maq-api research-data register`` only (no web upload of market data).
Acquisition is separate from validation: nothing here runs a backtest, a validator or a campaign.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import ConfigDict, Field

from maq_api.research import prereg, spans
from maq_api.routes.config_center import Reauth
from maq_api.routes.deps import Ctx, Db
from maq_api.routes.research_learning import _write
from maq_api.services import config_versions as cv
from maq_api.services import research_costs as costs
from maq_api.services import research_datasets as dsets

router = APIRouter(tags=["research"])
DSKEY = Annotated[str, PathParam(pattern=r"^ds-[0-9a-f]{16}$")]


@router.get("/research/datasets")
def datasets(db: Db, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    items = dsets.listing(db)
    years = sorted({y for d in items for y in (d.get("years") or [])})
    return jsonable_encoder({
        "datasets": items, "years_covered": years,
        "historical_2018_2023": [y for y in years if "2018" <= y <= "2023"],
        "validation_spans": spans.register()["validation_spans"],
        "blocked": {"historical_data": "no 2018-2023 export is registered: the operator exports XAUUSD history (OD-34)"
                    if not any("2018" <= y <= "2023" for y in years) else None,
                    "classification": "a V class needs an operator decision and a span-register commit"},
        "notice": "acquisition only: registration never validates, backtests or classifies on its own",
    })  # fmt: skip


@router.get("/research/acquisition")
def acquisition(db: Db, ctx: Ctx, response: Response) -> Any:
    from maq_api.research.acquisition import downloader

    response.headers["Cache-Control"] = "no-store"
    root = ctx.settings.research_acquisition_dir
    view = downloader.status(root)
    registered = {d["sha256"]: d["key"] for d in dsets.listing(db)}
    for p in view["partitions"]:
        sha = (p.get("derived") or {}).get("sha256")
        p["import"] = ({"status": "registered", "dataset": registered[sha]} if sha in registered else
                       {"status": "not_registered" if sha else "no_derived_file", "dataset": None})  # fmt: skip
    view["notice"] = (
        "acquisition only: downloads run as the host/container command research-data acquire; "
        "third-party data are never a broker account's execution cost and never V automatically"
    )
    return jsonable_encoder(view)


@router.get("/research/datasets/{key}")
def dataset(db: Db, response: Response, key: DSKEY) -> Any:
    response.headers["Cache-Control"] = "no-store"
    found = dsets.manifest(db, key)
    if found is None:
        raise HTTPException(404, "dataset not found")
    return jsonable_encoder(found)


@router.get("/research/cost-profiles")
def cost_profiles(db: Db, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder({"profiles": costs.listing(db), "scenarios": costs.STANDARD_SCENARIOS,
                             "components": list(costs.COMPONENTS), "bases": list(costs.BASES),
                             "notice": "observed values name their source; modeled values state their assumption; "
                                       "unavailable values are null and never estimated"})  # fmt: skip


class CostBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    account: dict[str, Any]
    spread_by_session: dict[str, Any]
    components: dict[str, Any]
    scenarios: dict[str, Any] = Field(default_factory=lambda: dict(costs.STANDARD_SCENARIOS))
    note: str | None = Field(default=None, max_length=500)
    # H7: the techi-financing-model/1 of a documented broker symbol specification (absent = the earlier body)
    financing: dict[str, Any] | None = None


@router.post("/research/cost-profiles")
def create_cost_profile(body: CostBody, request: Request, ctx: Ctx) -> JSONResponse:
    fields = body.model_dump(exclude={"password", "code"}, exclude_none=True)
    return _write(ctx, request, body, lambda db, actor: costs.create(db, actor, fields))


@router.get("/research/protocols")
def protocols(db: Db, ctx: Ctx, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    from maq_api.research import ledger_cache, trial_ledger  # noqa: F401 (trial_ledger used below)

    ledger = ledger_cache.get(db, sessions=ctx.database.session)  # v03.22.0: display only (stale-while-revalidate)
    drafts = []
    for d in cv.documents(db, prereg.KIND):
        row = cv.get_version(db, prereg.KIND, d["key"], d["latest_version"])
        drafts.append({**cv.view(row), "versions": d["latest_version"]})
    skeleton = prereg.first_v2_draft(strategy_version="0" * 64, n_raw=int(ledger["n_raw"]), n_sel=int(ledger["n_sel"]), cost_profile=None,
                                     hypotheses=[])  # fmt: skip
    return jsonable_encoder({"drafts": drafts, "skeleton": skeleton, "skeleton_blockers": prereg.blockers(skeleton),
                             "gates": prereg.GATES, "power_floor": prereg.POWER_FLOOR,
                             "notice": "a protocol is a draft record: no campaign runs from here"})  # fmt: skip


class ProtocolBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    protocol: dict[str, Any]


@router.post("/research/protocols")
def store_protocol(body: ProtocolBody, request: Request, ctx: Ctx) -> JSONResponse:
    def work(db: Any, actor: str) -> dict[str, Any]:
        n = len(cv.documents(db, prereg.KIND)) + 1
        return cv.view(
            cv.propose(
                db, actor, prereg.KIND, f"pr-{n:04d}", dict(body.protocol), note="protocol draft"
            )
        )

    return _write(ctx, request, body, work)


# ---------------------------------------------------------------------------- AD-05 / AD-06 factor studies
FSKEY = Annotated[str, PathParam(pattern=r"^fs-[0-9]{4}$")]


def _eligible_datasets(db: Any) -> list[dict[str, Any]]:
    """Registered MT5 exports (the broker's own data) with their D span coverage (classification only)."""
    out = []
    for item in dsets.listing(db):
        c = dsets.manifest(db, item["key"]) or {}
        if str(c.get("source_kind")) != "mt5_export":
            continue
        first, last = (c.get("time") or {}).get("first_utc"), (c.get("time") or {}).get("last_utc")
        found = spans.classify(first, last) if first and last else None
        out.append({"key": item["key"], "sha256": c.get("sha256"), "source": c.get("source"),
                    "broker": c.get("broker"), "timeframe": c.get("timeframe"), "first_utc": first, "last_utc": last,
                    "rows": c.get("rows"), "quality": c.get("quality"),
                    "span_class": None if found is None else found["span_class"],
                    "spans": None if found is None else found["spans"]})  # fmt: skip
    return out


@router.get("/research/factor-studies")
def factor_studies_view(db: Db, response: Response) -> Any:
    from maq_api.research import factor_studies as fs

    response.headers["Cache-Control"] = "no-store"
    rows = []
    for content in fs.studies(db):
        decision = ((content.get("results") or {}).get("classification") or {}).get("factors") or {}
        rows.append({"name": content["name"], "status": content["status"], "looks": content["looks"],
                     "protocol_sha256": content["protocol_sha256"], "spans": [s["span_id"] for s in content["spans"]],
                     "classes": {k: v["class"] for k, v in decision.items()}, "created_at": content.get("created_at"),
                     "key": content.get("key")})  # fmt: skip
    return jsonable_encoder({"catalog": fs.catalog_view(), "budget": fs.budget(db), "studies": rows,
                             "datasets": _eligible_datasets(db), "notice": fs.NOTICE})  # fmt: skip


@router.get("/research/factor-studies/{key}")
def factor_study_view(db: Db, response: Response, key: FSKEY) -> Any:
    from maq_api.research import factor_studies as fs

    response.headers["Cache-Control"] = "no-store"
    try:
        _, content = fs.latest(db, key)
    except cv.VersionError as error:
        raise HTTPException(error.status, error.body()) from error
    return jsonable_encoder({"key": key, **content, "budget": fs.budget(db)})


class FactorStudyBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=120)
    spans: list[dict[str, Any]] = Field(min_length=1, max_length=2)


@router.post("/research/factor-studies")
def create_factor_study(body: FactorStudyBody, request: Request, ctx: Ctx) -> JSONResponse:
    from maq_api.research import factor_studies as fs

    return _write(ctx, request, body, lambda db, actor: fs.create(db, actor, {"name": body.name,
                                                                                "spans": body.spans}))  # fmt: skip


class FactorActionBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern=r"^(start|cancel)$")


@router.post("/research/factor-studies/{key}/actions")
def factor_study_action(key: FSKEY, body: FactorActionBody, request: Request, ctx: Ctx) -> JSONResponse:
    from maq_api.research import factor_studies as fs

    return _write(ctx, request, body, lambda db, actor: fs.act(db, actor, key, body.action))


# ---------------------------------------------------------------------------- G4-C confirmatory claims (MCI)
G4CKEY = Annotated[str, PathParam(pattern=r"^g4c-[0-9]{4}$")]


@router.get("/research/confirmatory")
def confirmatory_view(db: Db, response: Response) -> Any:
    from maq_api.research import confirmatory as g4c
    from maq_api.research import confirmatory_spans as cs

    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder({"ledger": g4c.ledger(db), "claims": g4c.claims(db), "register": cs.register(),
                             "binding_active": g4c.binding_active(db), "activation": g4c.activation(db),
                             "acceptance": {"evidence": g4c.ACCEPTANCE_EVIDENCE, "sha256": g4c.ACCEPTANCE_SHA256,
                                            "rule": g4c.FORMAT, "hac_method": g4c.HAC_METHOD,
                                            "dsr_threshold": g4c.DSR_THRESHOLD,
                                            "lifetime_alpha": g4c.LIFETIME_ALPHA},
                             "notice": "G4-C is separate from the exploratory G4 (N_sel unchanged); a look runs only "
                                       "from a separately approved protocol, never from this page"})  # fmt: skip


class ConfirmatoryBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    hypothesis: str = Field(min_length=20, max_length=2000)
    family: str = Field(min_length=3, max_length=63)
    mechanism: str = Field(default="", max_length=500)
    strategy_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    parameters_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    cost_model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    primary_endpoint: dict[str, Any]
    horizons: dict[str, Any]
    windows: list[dict[str, str]] = Field(min_length=1, max_length=8)
    null_controls: list[dict[str, Any]] = Field(default_factory=list, max_length=8)
    data: dict[str, str]


@router.post("/research/confirmatory")
def create_confirmatory(body: ConfirmatoryBody, request: Request, ctx: Ctx) -> JSONResponse:
    from maq_api.research import confirmatory as g4c

    fields = body.model_dump(exclude={"password", "code"})
    return _write(ctx, request, body, lambda db, actor: g4c.create(db, actor, fields))


class ConfirmatoryActionBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern=r"^(register|approve|cancel)$")


@router.post("/research/confirmatory/{key}/actions")
def confirmatory_action(key: G4CKEY, body: ConfirmatoryActionBody, request: Request, ctx: Ctx) -> JSONResponse:
    from maq_api.research import confirmatory as g4c

    fresh = body.password is not None and body.code is not None  # the reauth window never approves (OD-G4C-1)
    return _write(ctx, request, body, lambda db, actor: g4c.act(db, actor, key, body.action, fresh_reauth=fresh))


# ---------------------------------------------------------------------------- v03.21.2: the one-time execution
def _global_ledger(db: Any) -> dict[str, Any] | None:
    from maq_api.research import trial_ledger
    from maq_api.routes.research_learning import _all_returns
    from maq_api.services import research_experiments as exps

    try:
        return dict(trial_ledger.accounting(db, _all_returns(db), exps.reruns(db), exps.stress_scenarios(db),
                                            exps.reevaluations(db)))  # fmt: skip
    except Exception:  # an unreadable ledger never authorizes an execution (fail closed)
        return None


@router.get("/research/confirmatory/frozen")
def confirmatory_frozen(response: Response) -> Any:
    """The frozen claim bodies this release can execute (draft import only: creating the draft stays an operator
    action) and the summary of their protocols; no observation."""
    import json as _json

    from maq_api.research import confirmatory_exec as cx

    response.headers["Cache-Control"] = "no-store"
    body = cx.frozen_claim_body()
    raw = cx.protocol_bytes(body["parameters_sha256"])
    return jsonable_encoder({"claim_body": body, "claim_body_sha256": cx.FROZEN_CLAIM_BODY_SHA256,
                             "protocol": cx.summary(_json.loads(raw), body["parameters_sha256"]) if raw else None})


@router.get("/research/confirmatory/{key}/look-preflight")
def confirmatory_execution(key: G4CKEY, db: Db, request: Request, response: Response) -> Any:
    """The final execution confirmation: every check, the identities to confirm and the irreversible warning."""
    from maq_api.research import confirmatory_exec as cx

    response.headers["Cache-Control"] = "no-store"
    from maq_api.research import ledger_cache

    try:  # display only: the authorization (POST .../look) recomputes the ledger fresh
        view = cx.preflight(db, key, global_ledger=ledger_cache.get(db, sessions=_ctx_sessions(request)))
    except cv.VersionError as error:
        return JSONResponse(error.body(), error.status)
    view["host_register"] = cx.register_state(db)
    return jsonable_encoder(view)


class ExecuteBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    claim: str = Field(pattern=r"^g4c-[0-9]{4}$")
    protocol_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    engine_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    dataset_id: str = Field(min_length=1, max_length=64)
    cost_model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    acknowledge_irreversible: bool


@router.post("/research/confirmatory/{key}/look")
def confirmatory_execute(key: G4CKEY, body: ExecuteBody, request: Request, ctx: Ctx) -> JSONResponse:
    """The operator's ONE-TIME execution authorization (FRESH password + TOTP, the exact identities echoed): consumes
    the claim atomically; the research worker runs the frozen protocol in the isolated sandbox."""
    from maq_api.research import confirmatory_exec as cx

    fresh = body.password is not None and body.code is not None  # the reauth window never executes
    confirm = body.model_dump(include={"claim", "protocol_sha256", "engine_sha256", "dataset_id", "cost_model_sha256"})
    if confirm["claim"] != key:
        return JSONResponse({"error": "confirmation_mismatch", "message": "the confirmed claim is not this claim"}, 422)
    return _write(ctx, request, body, lambda db, actor: cx.authorize(
        db, actor, key, confirm, fresh_reauth=fresh, acknowledged=body.acknowledge_irreversible,
        global_ledger=_global_ledger(db)))  # fmt: skip


@router.get("/research/confirmatory/{key}/report")
def confirmatory_report(key: G4CKEY, ctx: Ctx, db: Db, response: Response) -> Any:
    """The downloadable report of a recorded look (the sealed claim and the verified result file)."""
    from maq_api.research import confirmatory as g4c
    from maq_api.research import confirmatory_exec as cx

    response.headers["Cache-Control"] = "no-store"
    try:
        _, content = g4c.latest(db, key)
    except cv.VersionError as error:
        return JSONResponse(error.body(), error.status)
    if content["status"] not in ("evaluated", "failed") or not content.get("look_claimed_at"):
        return JSONResponse({"error": "no_result", "message": "the look has no recorded result"}, 409)
    folder = ctx.settings.research_evidence_dir
    response.headers["Content-Disposition"] = f'attachment; filename="{key}-report.json"'
    return jsonable_encoder(cx.report({**content, "key": key}, folder))


# ---------------------------------------------------------------------------- v03.22.0: monitoring and overviews
@router.get("/monitor")
def executions_monitor(db: Db, response: Response) -> Any:
    """U1: every execution (research jobs, campaigns, factor studies, confirmatory looks, AI PAPER analyses) in one
    presentation model; technical outcome and verdict apart; telemetry only where recorded. Read only."""
    from maq_api.research import executions

    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder(executions.monitor(db))


@router.get("/monitor/active")
def executions_active(db: Db, response: Response) -> Any:
    """U1: the compact header indicator (active executions only; cheap)."""
    from maq_api.research import executions

    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder(executions.active_summary(db))


def _ctx_sessions(request: Request) -> Any:
    return request.app.state.context.database.session


@router.get("/research/program-summary")
def program_summary(db: Db, request: Request, response: Response) -> Any:
    """U2.3: the research program overview (authoritative records; the global ledger from the display cache)."""
    from maq_api.research import program_view

    response.headers["Cache-Control"] = "no-store"
    from maq_api.research import ledger_cache

    try:
        ledger: dict[str, Any] | None = ledger_cache.get(db, sessions=_ctx_sessions(request))
    except Exception:
        ledger = None
    return jsonable_encoder(program_view.program_summary(db, global_ledger=ledger))


@router.get("/research/data-governance")
def data_governance(db: Db, response: Response) -> Any:
    """U4.3: every XAUUSD span with class, provider, coverage, exposure and permitted use (registers only)."""
    from maq_api.research import program_view

    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder(program_view.data_governance(db))


@router.get("/research/confirmatory/{key}/result-summary")
def confirmatory_result_summary(key: G4CKEY, ctx: Ctx, db: Db, response: Response) -> Any:
    """U2.2: summary statistics of a RECORDED look from its sealed result file (sha256 verified); never before."""
    from maq_api.research import confirmatory as g4c
    from maq_api.research import confirmatory_exec as cx

    response.headers["Cache-Control"] = "no-store"
    try:
        _, content = g4c.latest(db, key)
        return jsonable_encoder(cx.result_summary({**content, "key": key}, ctx.settings.research_evidence_dir))
    except cv.VersionError as error:
        return JSONResponse(error.body(), error.status)


@router.get("/research/econ-calendar")
def econ_calendar_view(response: Response) -> Any:
    """MCI: the reviewed 2010-2017 US macro release schedule (CPI, NFP, FOMC): completeness and events; no values."""
    from maq_api.research import econ_calendar as ec

    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder({"completeness": ec.completeness(), "events": list(ec.events())})


class ActivationBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern=r"^(activate|deactivate)$")
    note: str = Field(default="", max_length=300)


@router.post("/research/confirmatory/activation")
def confirmatory_activation(body: ActivationBody, request: Request, ctx: Ctx) -> JSONResponse:
    """The operator's G4-C activation (FRESH password + TOTP) or deactivation; never an agent or a setting."""
    from maq_api.research import confirmatory as g4c

    fresh = body.password is not None and body.code is not None
    return _write(ctx, request, body, lambda db, actor: g4c.set_activation(db, actor, body.action,
                                                                           fresh_reauth=fresh, note=body.note))
