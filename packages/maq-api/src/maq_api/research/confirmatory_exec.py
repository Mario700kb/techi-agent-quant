"""v03.21.2 (R013-EV execution workflow closure): the ONE-TIME confirmatory look of an approved G4-C claim,
``techi-g4c-exec/1``.

The statistics (``confirmatory``: N_conf, families, alpha, ``decide``) and the frozen runner
(``research_engine.r013ev_look``) are unchanged. This module is the execution control plane between them:

* Frozen protocols are package data, byte for byte (``frozen/``): a claim executes only the protocol whose sha256 is
  its sealed ``parameters_sha256``; the engine, cost-scenario and dataset identities must equal the claim's sealed
  values. Nothing here edits a protocol, a parameter or a cost scenario.
* ``preflight`` lists every check (identity, counts, windows inside E, embargo, family / alpha, the ledgers and their
  floor, the host consumption register, nothing else in flight); ``authorize`` refuses unless every check passes,
  the operator gave a FRESH password + TOTP, echoed the exact claim / protocol / engine / dataset / cost identities
  and acknowledged the irreversible consumption. It then claims the look (``confirmatory.claim_look``) and writes the
  immutable execution authorization in the SAME claim version (optimistic concurrency: a second request, a double
  click, a refresh or a retry finds the claim ``looking`` and is refused; two racing requests conflict on the version).
* The research worker (no operator identity, ``system`` writes with their own audit rows) launches the sandbox through
  the host launcher (kind ``confirmatory_look``: network none, read-only, exactly the protocol's partitions mounted
  read-only), records ``launched`` BEFORE the request is written, and records the result (pass / fail) or the failure
  (``inconclusive`` / ``failed_technical``): every outcome stays counted; nothing is ever retried as a new look.
* Rollback safety: the launcher keeps a ROOT-owned consumption register on the host (outside the database, the images
  and the backups); the worker publishes it here (``HOST_REGISTER_KEY``) and ``preflight`` refuses an execution while
  the register is stale or lists the protocol or an overlapping window. A restored database therefore cannot make a
  consumed span executable again, and the launcher refuses a second consumption whatever the database says.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.security import audit

from . import confirmatory as g4c
from . import confirmatory_spans as cs

FORMAT: Final = "techi-g4c-exec/1"
RESULT_FORMAT: Final = "techi-r013ev-look/1"
FROZEN_DIR: Final = Path(__file__).with_name("frozen")
#: the frozen protocols this release may execute: sha256 -> package file (byte-exact copies of docs/evidence/r013ev)
FROZEN_PROTOCOLS: Final[dict[str, str]] = {
    "f93919b8ee84e678c6eec4f9d9880cb8a03ee67d19f1bc2795939c6c827df930": "r013ev_protocol_f93919b8.json",
}
FROZEN_CLAIM_BODY: Final = "r013ev_claim_body.json"
FROZEN_CLAIM_BODY_SHA256: Final = "d4e9f1b1075550f82fc86042e3297ee3181ae3286915602fb5781861e65b8088"
HOST_REGISTER_KEY: Final = "confirmatory_host_register"
HOST_REGISTER_FORMAT: Final = "techi-confirm-register/1"
REGISTER_MAX_AGE: Final = timedelta(minutes=15)
INCONCLUSIVE_REFUSED_SHARE: Final = 0.20  # the frozen protocol's rule
PHASES: Final = ("authorized", "launched", "recorded")
_TEST_PROTOCOLS: dict[str, bytes] | None = None  # pytest seam only


class ExecError(g4c.ConfirmatoryError):
    pass


def _refuse(code: str, message: str, status: int = 409) -> ExecError:
    return ExecError(status, code, message, None)


def _now() -> datetime:
    return datetime.now(UTC)


def use_test_protocols(value: dict[str, bytes] | None) -> None:
    """TEST-ONLY: synthetic protocols (raises outside pytest)."""
    import sys

    if "pytest" not in sys.modules:
        raise RuntimeError("the frozen-protocol test seam is for tests only")
    global _TEST_PROTOCOLS
    _TEST_PROTOCOLS = value


def protocol_bytes(sha: str) -> bytes | None:
    """The frozen protocol with this sha256 (verified), or None."""
    if _TEST_PROTOCOLS is not None:
        raw = _TEST_PROTOCOLS.get(sha)
    else:
        name = FROZEN_PROTOCOLS.get(sha)
        raw = (FROZEN_DIR / name).read_bytes() if name else None
    if raw is None or hashlib.sha256(raw).hexdigest() != sha:
        return None
    return raw


def frozen_claim_body() -> dict[str, Any]:
    raw = (FROZEN_DIR / FROZEN_CLAIM_BODY).read_bytes()
    if hashlib.sha256(raw).hexdigest() != FROZEN_CLAIM_BODY_SHA256:
        raise _refuse("frozen_claim_changed", "the packaged claim body is not the frozen one", 500)
    return dict(json.loads(raw))


def cost_sha256(proto: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(proto["cost_scenarios"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def read_span(proto: Mapping[str, Any]) -> tuple[datetime, datetime]:
    """The whole time range the look reads: the first window start to the last window end."""
    pre, post = (timedelta(seconds=proto["read_window"][k]) for k in ("pre_s", "post_s"))
    times = [datetime.fromisoformat(e["utc"]) for e in proto["events"]]
    return min(times) - pre, max(times) + post


def summary(proto: Mapping[str, Any], sha: str) -> dict[str, Any]:
    """What the operator reviews before the execution (identities, counts, costs, statistics); no observation."""
    roles: dict[str, int] = {}
    kinds: dict[str, int] = {}
    for e in proto["events"]:
        roles[e.get("role", "primary")] = roles.get(e.get("role", "primary"), 0) + 1
        if e.get("role", "primary") == "primary":
            kinds[e.get("kind", "?")] = kinds.get(e.get("kind", "?"), 0) + 1
    parts = proto["dataset"]["partitions"]
    start, end = read_span(proto)
    return {"protocol_sha256": sha, "format": proto.get("format"), "claim": proto.get("claim"),
            "engine_sha256": proto["engine_sha256"], "engine_files": proto.get("engine_files"),
            "cost_model_sha256": proto.get("cost_scenarios_sha256"), "cost_recomputed": cost_sha256(proto),
            "dataset_id": proto["dataset"].get("dataset_id"), "source": proto["dataset"].get("source"),
            "symbol": proto["dataset"].get("symbol"), "partitions": len(parts),
            "first_partition": parts[0]["partition"] if parts else None,
            "last_partition": parts[-1]["partition"] if parts else None,
            "rows": sum(int(p.get("rows") or 0) for p in parts),
            "primary_events": roles.get("primary", 0), "control_events": roles.get("control", 0),
            "primary_by_kind": kinds, "read_window": proto["read_window"],
            "read_span": [start.isoformat(), end.isoformat()], "parameters": proto["parameters"],
            "cost_scenarios": proto["cost_scenarios"], "endpoint_scenario": proto["endpoint_scenario"],
            "endpoint": proto.get("endpoint"), "statistics": proto.get("statistics"), "span": proto.get("span"),
            "decisions": proto.get("decisions"), "one_look": proto.get("one_look")}  # fmt: skip


# ---------------------------------------------------------------------------- the host consumption register
def register_state(session: Session) -> dict[str, Any] | None:
    from maq_api.db.models import DashboardSetting

    row = session.get(DashboardSetting, HOST_REGISTER_KEY)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else None


def publish_register(
    session: Session, entries: list[dict[str, Any]], *, error: str | None = None
) -> None:
    """Research worker: the launcher's root-owned register as it reads it (every tick; never edited here)."""
    from maq_api.db.models import DashboardSetting

    value = {"format": HOST_REGISTER_FORMAT, "reported_at": _now().isoformat(), "entries": entries,
             "error": error}  # fmt: skip
    row = session.get(DashboardSetting, HOST_REGISTER_KEY)
    if row is None:
        session.add(DashboardSetting(key=HOST_REGISTER_KEY, value=value))
    else:
        row.value = value


def _consumed(
    register: Mapping[str, Any] | None, sha: str, span: tuple[datetime, datetime]
) -> list[str]:
    hits = []
    for e in (register or {}).get("entries") or []:
        try:
            a, b = datetime.fromisoformat(e["span_start"]), datetime.fromisoformat(e["span_end"])
        except (KeyError, TypeError, ValueError):
            hits.append(f"unreadable register entry {str(e)[:80]}")
            continue
        if e.get("protocol_sha256") == sha or (a < span[1] and span[0] < b):
            hits.append(
                f"{e.get('claim')} {str(e.get('protocol_sha256'))[:12]} consumed {e.get('started_at')}"
            )
    return hits


# ---------------------------------------------------------------------------- preflight / authorization
def in_flight(session: Session) -> list[str]:
    return [c["key"] for c in g4c.claims(session) if c["status"] == "looking"]


def preflight(
    session: Session, key: str, *, global_ledger: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Every check of the one-time execution of ``key``; ``ready`` only when all pass. Reads no observation."""
    from . import ledger_floor

    _, content = g4c.latest(session, key)
    checks: list[dict[str, Any]] = []

    def check(cid: str, ok: bool, detail: str) -> None:
        checks.append({"id": cid, "ok": bool(ok), "detail": detail})

    sha = str(content.get("parameters_sha256") or "")
    raw = protocol_bytes(sha)
    proto = json.loads(raw) if raw else None
    check("claim_approved", content["status"] == "approved", f"status {content['status']}")
    check(
        "not_consumed",
        not content.get("look_claimed_at"),
        f"look claimed {content.get('look_claimed_at')}"
        if content.get("look_claimed_at")
        else "never looked",
    )
    check(
        "g4c_active",
        g4c.binding_active(session),
        "operator activation of techi-g4c/1 with the pinned acceptance",
    )
    sealed = content.get("preregistration_sha256")
    check("preregistration_sealed", bool(sealed) and hashlib.sha256(g4c.canonical(g4c._frozen(content))).hexdigest()
          == sealed, f"preregistration {str(sealed)[:16]}")  # fmt: skip
    check(
        "protocol_frozen",
        proto is not None,
        f"protocol {sha[:16]} {'packaged and verified' if proto else 'unknown'}",
    )
    if proto is not None:
        s = summary(proto, sha)
        check("protocol_claim", proto.get("claim") == key, f"protocol names {proto.get('claim')}")
        check(
            "engine_identity",
            proto["engine_sha256"] == content.get("strategy_version"),
            f"engine {proto['engine_sha256'][:16]} / claim {str(content.get('strategy_version'))[:16]}",
        )
        check(
            "cost_identity",
            s["cost_recomputed"] == s["cost_model_sha256"] == content.get("cost_model_sha256"),
            f"cost scenarios {s['cost_recomputed'][:16]}",
        )
        check("dataset_identity", s["dataset_id"] == (content.get("data") or {}).get("dataset_id")
              and s["source"] == (content.get("data") or {}).get("source"), f"dataset {s['dataset_id']}")  # fmt: skip
        check(
            "events",
            s["primary_events"] > 0 and s["primary_events"] == s["control_events"],
            f"{s['primary_events']} primary + {s['control_events']} fixed controls",
        )
        start, end = read_span(proto)
        outside = [e["id"] for e in proto["events"] if cs.classify(
            (datetime.fromisoformat(e["utc"]) - timedelta(seconds=proto["read_window"]["pre_s"])).isoformat(),
            (datetime.fromisoformat(e["utc"]) + timedelta(seconds=proto["read_window"]["post_s"])).isoformat(),
        )["class"] != "E"]  # fmt: skip
        months = {p["partition"] for p in proto["dataset"]["partitions"]}
        bad_months = [
            m
            for m in months
            if cs.classify(f"{m}-01T00:00:00+00:00", f"{m}-02T00:00:00+00:00")["class"] != "E"
        ]
        check("windows_in_e", not outside and not bad_months,
              f"{len(proto['events'])} read windows and {len(months)} partitions inside E"
              if not outside and not bad_months else f"outside E: {(outside + bad_months)[:5]}")  # fmt: skip
        check(
            "claim_window",
            all(
                cs._aware(w["start"]) <= start and end <= cs._aware(w["end"])
                for w in content["windows"][:1]
            ),
            "the read span lies inside the claim's window",
        )
        horizons = content.get("horizons") or {}
        check("embargo", cs.embargo_covers(int(horizons.get("lookback_sessions") or 0),
                                           float(horizons.get("holding_sessions") or 0)),
              f"registered embargo {cs.EMBARGO[0].date()} .. {cs.EMBARGO[1].date()}")  # fmt: skip
        led = g4c.ledger(session)
        fam = next((f for f in led["families"] if f["family"] == content.get("family")), None)
        stats = proto.get("statistics") or {}
        alpha_ok = (
            fam is not None
            and abs(fam["alpha"] / fam["units"] - float(stats.get("alpha") or -1)) < 1e-12
        )
        check("family_alpha", fam is not None and alpha_ok and fam["index"] == stats.get("family_index_expected")
              and fam["units"] == stats.get("family_size"),
              f"family {content.get('family')} index {fam and fam['index']} units {fam and fam['units']} alpha "
              f"{fam and round(fam['alpha'] / fam['units'], 10)} (frozen {stats.get('alpha')})")  # fmt: skip
        check("n_conf", led["n_conf"] == stats.get("n_conf_after_approval") and not ledger_floor.regressions(
            {"n_sel": 10**9, "n_raw": 10**9, "components": dict(ledger_floor.floor()["components"])}, n_conf=led["n_conf"]),
            f"N_conf {led['n_conf']} (frozen {stats.get('n_conf_after_approval')})")  # fmt: skip
        burned = [
            b["claim"]
            for b in led["burned_windows"]
            if b["claim"] != key and g4c._overlaps(b, {"start": start, "end": end})
        ]
        check(
            "windows_unburned",
            not burned,
            f"burned by {burned}" if burned else "no earlier look read these windows",
        )
        reg = register_state(session)
        fresh = reg is not None and not reg.get("error") and \
            _now() - datetime.fromisoformat(reg["reported_at"]) <= REGISTER_MAX_AGE  # fmt: skip
        hits = _consumed(reg, sha, (start, end))
        check("host_register", fresh and not hits,
              "the host consumption register (reported by the research worker) lists no consumption"
              if fresh and not hits else (f"consumed on the host: {hits}" if hits else
                                          f"register stale or unreadable ({reg and reg.get('reported_at')})"))  # fmt: skip
    else:
        s = None
    others = [k for k in in_flight(session) if k != key]
    check(
        "nothing_in_flight",
        not others,
        f"looks in flight: {others}" if others else "no other look in flight",
    )
    if global_ledger is not None:
        regressed = ledger_floor.regressions(global_ledger)
        check("global_ledger", global_ledger.get("status") == "complete" and not regressed,
              f"N_sel {global_ledger.get('n_sel')} N_raw {global_ledger.get('n_raw')} {global_ledger.get('status')}"
              + (f" {regressed}" if regressed else ""))  # fmt: skip
    return {"format": FORMAT, "claim": key, "status": content["status"], "ready": all(c["ok"] for c in checks),
            "checks": checks, "protocol": s,
            "confirm": {"claim": key, "protocol_sha256": sha, "engine_sha256": content.get("strategy_version"),
                        "dataset_id": (content.get("data") or {}).get("dataset_id"),
                        "cost_model_sha256": content.get("cost_model_sha256")},
            "warning": "IRREVERSIBLE: the execution consumes the confirmatory span E for this claim once and for all. "
                       "N_conf stays counted whatever the outcome; a failure or an inconclusive result is never "
                       "retried; a pass is not a qualification (OD-G4C-3: formal PAPER eligibility only after every "
                       "other gate and the operator's approval)."}  # fmt: skip


CONFIRM_KEYS: Final = (
    "claim",
    "protocol_sha256",
    "engine_sha256",
    "dataset_id",
    "cost_model_sha256",
)


def authorize(session: Session, actor: str, key: str, confirm: Mapping[str, Any], *, fresh_reauth: bool,
              acknowledged: bool, global_ledger: Mapping[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    """The operator's one-time execution authorization: consumes the claim (``looking``) atomically with it."""
    if not fresh_reauth:
        raise _refuse("fresh_reauth_required", "the execution needs a fresh password + TOTP", 403)
    if not acknowledged:
        raise _refuse("not_acknowledged", "acknowledge the irreversible consumption of span E", 422)
    if global_ledger is None:
        raise _refuse("ledger_unavailable", "the global trial ledger could not be computed", 409)
    view = preflight(session, key, global_ledger=global_ledger)
    failed = [c for c in view["checks"] if not c["ok"]]
    if failed:
        raise _refuse(
            "preflight_failed", "; ".join(f"{c['id']}: {c['detail']}" for c in failed)[:900]
        )
    wrong = [k for k in CONFIRM_KEYS if confirm.get(k) != view["confirm"][k]]
    if wrong:
        raise _refuse("confirmation_mismatch", f"the confirmed identities differ: {wrong}", 422)
    now = _now().isoformat()
    execution = {"format": FORMAT, "phase": "authorized", "authorized_at": now, "authorized_by": actor,
                 **{k: view["confirm"][k] for k in CONFIRM_KEYS if k != "claim"},
                 "checks_sha256": hashlib.sha256(g4c.canonical(view["checks"])).hexdigest(),
                 "execution_id": hashlib.sha256(f"{key}|{view['confirm']['protocol_sha256']}|{now}".encode()).hexdigest()[:24]}  # fmt: skip
    claimed = g4c.claim_look(session, actor, key, execution=execution)
    audit.append(session, action="research.confirmatory_execution_authorized", target_type=g4c.KIND, target_id=key,
                 actor=actor, severity="warning",
                 summary=f"one-time confirmatory look of {key} authorized: span E consumed for this claim",
                 details={"execution": execution, "checks": [c["id"] for c in view["checks"]]})  # fmt: skip
    return claimed


# ---------------------------------------------------------------------------- research worker
def pending(session: Session) -> list[dict[str, Any]]:
    """Claims whose look is claimed and whose execution is not recorded (worker only)."""
    return [c for c in g4c.claims(session) if c["status"] == "looking"]


def _write(session: Session, key: str, content: dict[str, Any], version: int, note: str) -> None:
    from maq_api.services import config_versions as cv

    cv.propose(session, None, g4c.KIND, key, content, base_version=version, note=note, system=True)


def mark_launched(
    session: Session, key: str, *, name: str, worker: str, job_dir: str
) -> dict[str, Any]:
    """BEFORE the launch request is written: the execution is ``launched`` (a restart never launches it again)."""
    version, content = g4c.latest(session, key)
    execution = dict(content.get("execution") or {})
    if content["status"] != "looking" or execution.get("phase") != "authorized":
        raise _refuse("invalid_phase", f"{key}: {content['status']} / {execution.get('phase')}")
    execution.update(
        phase="launched",
        launch_name=name,
        launched_at=_now().isoformat(),
        worker=worker,
        job_dir=job_dir,
    )
    content["execution"] = execution
    _write(session, key, content, version, "confirmatory look launched")
    audit.append(session, action="research.confirmatory_execution_launched", target_type=g4c.KIND, target_id=key,
                 summary=f"confirmatory look of {key} handed to the host launcher ({name})",
                 details={"execution_id": execution.get("execution_id"), "launch": name, "worker": worker})  # fmt: skip
    return execution


def check_result(
    content: Mapping[str, Any], proto: Mapping[str, Any], body: Mapping[str, Any]
) -> list[str]:
    """Why a runner result does not belong to this claim and protocol (empty = sealed and consistent)."""
    problems = []
    digest = body.get("digest")
    rest = {k: v for k, v in body.items() if k != "digest"}
    if hashlib.sha256(json.dumps(rest, sort_keys=True).encode()).hexdigest() != digest:
        problems.append("digest mismatch")
    if body.get("format") != RESULT_FORMAT:
        problems.append(f"format {body.get('format')}")
    if body.get("claim") != content.get("key"):
        problems.append(f"claim {body.get('claim')}")
    if body.get("protocol_sha256") != content.get("parameters_sha256"):
        problems.append("protocol sha256")
    if body.get("engine_sha256") != proto["engine_sha256"] or body.get(
        "engine_sha256"
    ) != content.get("strategy_version"):
        problems.append("engine sha256")
    if body.get("endpoint_scenario") != proto["endpoint_scenario"]:
        problems.append("endpoint scenario")
    primary = sum(1 for e in proto["events"] if e.get("role", "primary") == "primary")
    if body.get("primary_events") != primary or len(body.get("events") or []) != len(
        proto["events"]
    ):
        problems.append("event counts")
    if body.get("evaluated") != len(body.get("sample") or []) or \
            body.get("evaluated", 0) + len(body.get("refused") or []) != primary:  # fmt: skip
        problems.append("sample counts")
    return problems


def record(session: Session, key: str, *, body: Mapping[str, Any] | None, failure: str | None,
           evidence: Mapping[str, Any] | None, launch: Mapping[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    """The outcome of the launched look: pass / fail (G4-C ``decide``), ``inconclusive`` (the frozen rule: more than
    20 % of the primary events refused or T below the minimum) or ``failed_technical``. Always counted, never retried."""
    _, content = g4c.latest(session, key)
    content = {**content, "key": key}
    execution = {**(content.get("execution") or {}), "phase": "recorded", "recorded_at": _now().isoformat(),
                 **({"launcher": dict(launch)} if launch else {})}  # fmt: skip
    raw = protocol_bytes(str(content.get("parameters_sha256")))
    if failure is None and body is not None and raw is not None:
        proto = json.loads(raw)
        problems = check_result(content, proto, body)
        if problems:
            failure = "result_rejected: " + ", ".join(problems)
        else:
            primary = int(body["primary_events"])
            refused = len(body.get("refused") or [])
            min_t = int(content["primary_endpoint"]["min_t"])
            if refused > INCONCLUSIVE_REFUSED_SHARE * primary or int(body["evaluated"]) < min_t:
                out = g4c.record_result(session, None, key, None, verdict="inconclusive", evidence=evidence,
                                        execution=execution, system=True,
                                        failure=f"inconclusive: {refused}/{primary} primary events refused, "
                                                f"T = {body['evaluated']} (min {min_t})")  # fmt: skip
                _audit_recorded(session, key, out)
                return out
            out = g4c.record_result(session, None, key, [float(v) for v in body["sample"]], evidence=evidence,
                                    execution=execution, system=True)  # fmt: skip
            _audit_recorded(session, key, out)
            return out
    elif failure is None:
        failure = "no result" if raw is not None else "protocol not packaged"
    out = g4c.record_result(session, None, key, None, failure=failure, verdict="failed_technical",
                            evidence=evidence, execution=execution, system=True)  # fmt: skip
    _audit_recorded(session, key, out)
    return out


def _audit_recorded(session: Session, key: str, out: Mapping[str, Any]) -> None:
    audit.append(session, action="research.confirmatory_execution_recorded", target_type=g4c.KIND, target_id=key,
                 severity="warning" if out.get("verdict") == "pass" else "info",
                 summary=f"confirmatory look of {key} recorded: {out.get('verdict')} ({out.get('status')})",
                 details={"verdict": out.get("verdict"), "status": out.get("status"), "failure": out.get("failure"),
                          "evidence": out.get("evidence"),
                          "decision": (out.get("result") or {}).get("decision")})  # fmt: skip


def report(content: Mapping[str, Any], evidence_dir: Path | None) -> dict[str, Any]:
    """The downloadable report: the sealed claim (pre-registration, execution, verdict) and the sealed result file."""
    body = None
    ref = content.get("evidence") or {}
    if evidence_dir is not None and ref.get("file"):
        path = (evidence_dir / ref["file"]).resolve()
        if path.is_relative_to(evidence_dir.resolve()) and path.is_file():
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() == ref.get("sha256"):
                body = json.loads(raw)
    return {"format": "techi-g4c-report/1", "claim": dict(content), "result_file": body,
            "result_file_verified": body is not None,
            "notice": "a G4-C pass is not a qualification: formal PAPER eligibility only after every other gate and "
                      "the operator's approval (OD-G4C-3); no promotion, DEMO or lock change follows from it"}  # fmt: skip


# ---------------------------------------------------------------------------- the worker's execution tick
JOB_FORMAT: Final = "techi-confirm-look-job/1"
LAUNCH_FORMAT: Final = "techi-research-launch/1"
WALL_SECONDS: Final = 3600  # the launcher's CONFIRM_LIMITS
MARGIN_SECONDS: Final = 300


def read_register(folder: Path) -> tuple[list[dict[str, Any]], str | None]:
    """The launcher's root-owned register as the worker sees it (read-only mount); an unreadable one is an error."""
    try:
        names = sorted(
            p for p in folder.iterdir() if p.name.endswith(".json") and not p.name.startswith(".")
        )
        return [json.loads(p.read_text(encoding="utf-8")) for p in names], None
    except (OSError, ValueError) as error:
        return [], f"register unreadable: {type(error).__name__}"


class HostRun:
    """How the worker reaches the host launcher (request / result files) and its own directories. Every call is
    replaceable in tests (``write_request``, ``sleep``, ``clock``)."""

    def __init__(self, *, launch_dir: Path, work_root: Path, register_dir: Path, evidence_dir: Path, image: str,
                 worker: str, beat: Any = None, on_result: Any = None, sleep: Any = None, clock: Any = None,
                 wall_seconds: int = WALL_SECONDS, margin_seconds: int = MARGIN_SECONDS) -> None:  # fmt: skip
        import time

        self.launch_dir, self.work_root, self.register_dir = launch_dir, work_root, register_dir
        self.evidence_dir, self.image, self.worker = evidence_dir, image, worker
        self.beat = beat or (lambda _name: None)
        self.on_result = on_result
        self.sleep = sleep or time.sleep
        self.clock = clock or time.time
        self.wall_seconds, self.margin_seconds = wall_seconds, margin_seconds

    def write_request(self, name: str, inputs: Path, output: Path) -> None:
        import os

        body = {"format": LAUNCH_FORMAT, "name": name, "inputs": str(inputs), "output": str(output),
                "image": self.image, "kind": "confirmatory_look"}  # fmt: skip
        requests = self.launch_dir / "requests"
        tmp = requests / f".{name}.tmp"
        tmp.write_text(json.dumps(body), encoding="utf-8")
        os.replace(tmp, requests / f"{name}.json")

    def wait(self, name: str, deadline: float) -> dict[str, Any] | None:
        result = self.launch_dir / "results" / f"{name}.json"
        last = 0.0
        while self.clock() < deadline:
            if self.clock() - last >= 15:
                last = self.clock()
                self.beat(name)
            if result.exists():
                body = json.loads(result.read_text(encoding="utf-8"))
                result.unlink(missing_ok=True)
                if self.on_result is not None:  # v03.22.0: the execution monitor (best effort)
                    import contextlib

                    with contextlib.suppress(Exception):
                        self.on_result(name, body)
                return dict(body)
            self.sleep(1)
        return None


def _stage(host: HostRun, key: str, execution: Mapping[str, Any], raw: bytes) -> tuple[str, Path]:
    import os
    import secrets

    exec_id = str(execution["execution_id"])
    name = f"techi-research-{exec_id[:12]}-{secrets.token_hex(4)}"
    job_dir = host.work_root / f"confirm-{key}-{exec_id[:12]}"
    (job_dir / "in").mkdir(parents=True, exist_ok=True)
    (job_dir / "out").mkdir(exist_ok=True)
    if any((job_dir / "out").iterdir()):
        raise _refuse("output_not_empty", f"{job_dir}/out is not empty")
    job = {"format": JOB_FORMAT, "claim": key, "protocol_sha256": execution["protocol_sha256"],
           "execution_id": exec_id}  # fmt: skip
    for fname, data in (
        ("job.json", json.dumps(job, sort_keys=True).encode()),
        ("protocol.json", raw),
    ):
        path = job_dir / "in" / fname
        path.write_bytes(data)
        os.chmod(path, 0o440)
    return name, job_dir


def _seal(
    host: HostRun, key: str, job_dir: Path
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The runner's write-once result copied (write-once) into the evidence store; (body, evidence reference)."""
    import os

    out = job_dir / "out" / "result.json"
    if not out.is_file():
        return None, None
    raw = out.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    folder = host.evidence_dir / "confirmatory"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{key}-{sha[:16]}.json"
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != sha:
            raise _refuse("evidence_conflict", f"{target.name} exists with other bytes", 500)
    else:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o440)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
    try:
        body = json.loads(raw)
    except ValueError:
        return None, {
            "file": f"confirmatory/{target.name}",
            "sha256": sha,
            "bytes": len(raw),
            "parse": "failed",
        }
    return body, {"file": f"confirmatory/{target.name}", "sha256": sha, "bytes": len(raw),
                  "digest": body.get("digest") if isinstance(body, dict) else None}  # fmt: skip


def _finish(
    database: Any, host: HostRun, key: str, job_dir: Path, launched: Mapping[str, Any] | None
) -> str:
    failure: str | None
    if launched is None:
        failure = "interrupted: no launcher result before the deadline"
        body, evidence = _seal(
            host, key, job_dir
        )  # a finished run whose result file survived is still recorded
        if body is not None:
            failure = None
    elif launched.get("refused"):
        body, evidence = None, None
        failure = (
            f"launcher refused: {launched['refused']}: {str(launched.get('stderr', ''))[-300:]}"
        )
    elif int(launched.get("returncode", 1)) != 0:
        body, evidence = _seal(host, key, job_dir)
        failure = f"sandbox returncode {launched.get('returncode')}: {str(launched.get('stderr', ''))[-300:]}"
        body = None
    else:
        body, evidence = _seal(host, key, job_dir)
        failure = None if body is not None else "the sandbox wrote no result"
    if launched is not None and launched.get("image") not in (None, host.image):
        body, failure = None, "the launcher ran another image"
    launch = None if launched is None else {k: launched.get(k) for k in ("returncode", "refused", "started", "finished",
                                                                        "image", "telemetry")} | {"stderr": str(launched.get("stderr", ""))[-500:]}  # fmt: skip
    with database.session() as session:
        out = record(session, key, body=body, failure=failure, evidence=evidence, launch=launch)
    return f"{key} recorded: {out.get('verdict')}"


def worker_tick(database: Any, host: HostRun, *, admit: Any = None) -> list[str]:
    """One pass (research worker): publish the host register, then advance every claimed look. A look is launched
    at most once (``launched`` is committed before the request is written); a restart resumes the wait."""
    events: list[str] = []
    entries, error = read_register(host.register_dir)
    with database.session() as session:
        publish_register(session, entries, error=error)
        todo = [
            (c["key"], dict(c.get("execution") or {}), str(c.get("parameters_sha256")))
            for c in pending(session)
        ]
    for key, execution, sha in todo:
        phase = execution.get("phase")
        if phase == "authorized":
            raw = protocol_bytes(sha)
            if raw is None:
                with database.session() as session:
                    record(session, key, body=None, failure="protocol not packaged in this release", evidence=None,
                           launch=None)  # fmt: skip
                events.append(f"{key} failed: protocol not packaged")
                continue
            proto = json.loads(raw)
            if error is not None or _consumed({"entries": entries}, sha, read_span(proto)):
                if error is not None:
                    events.append(f"{key} waits: {error}")
                    continue
                with database.session() as session:
                    record(session, key, body=None, evidence=None, launch=None,
                           failure="the host register already lists this protocol or span: E was consumed before")  # fmt: skip
                events.append(f"{key} failed: consumed on the host")
                continue
            if admit is not None and not admit():
                events.append(f"{key} deferred: host memory")
                continue
            name, job_dir = _stage(host, key, execution, raw)
            with database.session() as session:
                mark_launched(session, key, name=name, worker=host.worker, job_dir=str(job_dir))
            deadline = host.clock() + host.wall_seconds + host.margin_seconds
            host.write_request(name, job_dir / "in", job_dir / "out")
            events.append(f"{key} launched {name}")
        elif phase == "launched":
            name, job_dir = str(execution["launch_name"]), Path(str(execution["job_dir"]))
            started = datetime.fromisoformat(str(execution["launched_at"])).timestamp()
            deadline = started + host.wall_seconds + host.margin_seconds
            events.append(f"{key} resumes the wait for {name}")
        else:
            continue
        launched = host.wait(name, deadline)
        events.append(_finish(database, host, key, job_dir, launched))
    if todo:  # the register a look just wrote is visible at once (not one tick later)
        entries, error = read_register(host.register_dir)
        with database.session() as session:
            publish_register(session, entries, error=error)
    return events


# ---------------------------------------------------------------------------- v03.22.0 (U2.2): the sealed result
def _stats(rs: list[float]) -> dict[str, Any] | None:
    import statistics as st

    if not rs:
        return None
    wins, losses = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    return {"n": len(rs), "mean_r": round(st.mean(rs), 4), "median_r": round(st.median(rs), 4),
            "sd_r": round(st.pstdev(rs), 4), "win_rate": round(sum(r > 0 for r in rs) / len(rs), 4),
            "profit_factor": round(wins / losses, 4) if losses else None, "sum_r": round(sum(rs), 2)}  # fmt: skip


def result_summary(content: Mapping[str, Any], evidence_dir: Path | None) -> dict[str, Any]:
    """Summary statistics of a RECORDED look, computed only from its sealed result file (sha256 verified against the
    claim) and the packaged protocol (event kinds); never from market data. Refused before the result is sealed."""
    if content.get("status") not in ("evaluated", "failed") or not content.get("look_claimed_at"):
        raise _refuse("no_result", "the look has no recorded result")
    body = report(content, evidence_dir)["result_file"]
    if body is None:
        raise _refuse("result_unavailable", "the sealed result file is not readable or its sha256 differs", 409)
    raw = protocol_bytes(str(content.get("parameters_sha256")))
    kinds = {e["id"]: e.get("kind") for e in json.loads(raw)["events"]} if raw else {}
    scenarios = sorted({s for e in body["events"] for s in e["scenarios"]})
    groups: dict[str, Any] = {}
    for role in ("primary", "control"):
        groups[role] = {}
        for sc in scenarios:
            rs = [e["scenarios"][sc]["r"] for e in body["events"] if e["role"] == role
                  and e["scenarios"][sc]["status"] == "evaluated" and e["scenarios"][sc]["r"] is not None]  # fmt: skip
            groups[role][sc] = _stats([float(r) for r in rs])
    endpoint = body["endpoint_scenario"]

    def split(key: Any) -> dict[str, Any]:
        bucket: dict[str, list[float]] = {}
        for e in body["events"]:
            s = e["scenarios"][endpoint]
            if e["role"] == "primary" and s["status"] == "evaluated" and s["r"] is not None:
                bucket.setdefault(str(key(e)), []).append(float(s["r"]))
        return {k: _stats(v) for k, v in sorted(bucket.items())}

    counters: dict[str, dict[str, int]] = {}
    fills: dict[str, dict[str, int]] = {}
    for sc in scenarios:
        counters[sc], fills[sc] = {}, {}
        for e in body["events"]:
            if e["role"] != "primary":
                continue
            s = e["scenarios"][sc]
            fills[sc][str(s.get("fills"))] = fills[sc].get(str(s.get("fills")), 0) + 1
            for k, v in (s.get("counters") or {}).items():
                counters[sc][k] = counters[sc].get(k, 0) + int(v)
    refused: dict[str, int] = {}
    for r in body.get("refused") or []:
        refused[str(r.get("reason"))] = refused.get(str(r.get("reason")), 0) + 1
    launcher = ((content.get("execution") or {}).get("launcher") or {})
    started, finished = _aware_ts(launcher.get("started")), _aware_ts(launcher.get("finished"))
    return {"format": "techi-g4c-result-summary/1", "claim": content.get("key"), "verdict": content.get("verdict"),
            "technical_outcome": "completed" if content.get("status") == "evaluated" or content.get("verdict") == "inconclusive"
            else "failed", "decision": content.get("result"), "evidence": content.get("evidence"),
            "protocol_sha256": body.get("protocol_sha256"), "engine_sha256": body.get("engine_sha256"),
            "endpoint_scenario": endpoint, "primary_events": body.get("primary_events"), "evaluated": body.get("evaluated"),
            "controls_evaluated": len(body.get("control_sample") or []), "refused": refused, "scenarios": groups,
            "by_kind": split(lambda e: kinds.get(e["event"], "?")), "by_year": split(lambda e: str(e["utc"])[:4]),
            "fills": fills, "counters": counters,
            "duration_s": round((finished - started).total_seconds(), 1) if started and finished else None,
            "telemetry": launcher.get("telemetry"),
            "notice": "statistics: the G4-C decision on the frozen endpoint scenario; the scenarios are MODELED execution "
                      "costs (rebuilt ask, event spread, slippage, latency, commission), not observed IC Markets fills"}  # fmt: skip


def _aware_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
