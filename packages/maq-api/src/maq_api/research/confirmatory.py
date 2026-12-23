"""MCI / OD-G4C-1..3 (2026-12-14): G4-C confirmatory research governance, ``techi-g4c/1``.

The exploratory G4 (``trial_ledger``, techi-trial-accounting/3, N_sel cumulative, DSR >= 0.95) is UNCHANGED and keeps
binding every exploratory result. G4-C is a SEPARATE confirmatory track for pre-registered hypotheses evaluated ONCE on
data never seen by the program (the reserved span E, ``confirmatory_spans``):

* Ledger ``N_conf``: cumulative over the program's lifetime, never reset. A claim counts from its APPROVAL; a cancelled
  or failed claim after approval stays counted (it could have been looked at). Fixed null controls are excluded only
  when they are declared ``fixed`` AND cannot influence the selection AND offer no route to acceptance (OD-G4C-2);
  any other control counts as a hypothesis.
* Families: a family is the set of claims registered under one ``family`` id before its first approval (then sealed:
  no member may join later). Family k (1-based, in order of first approval) spends alpha_k = 0.05 * 6 / (pi^2 k^2);
  each of its m_k hypotheses gets alpha_k / m_k (Bonferroni inside the family). Sum over every family <= 0.05: the
  lifetime family-wise error is bounded under ANY dependence between hypotheses, families and data, provided every
  p-value is valid (one look on unseen data: enforced below).
* Decision (BOTH required, never either): (1) the deflated Sharpe at the CUMULATIVE N_conf with the zero-skill sampling
  variance 1/T_eff (T_eff = T * gamma0 / long-run variance, never above T) is >= 0.95 (the G4
  threshold, unchanged); (2) the one-sided Newey-West (HAC) p-value of the primary endpoint is <= alpha_k / m_k.
  Plus the frozen minimum sample and direction.
* One look: the look is CLAIMED (committed) before any observation is read; a second look is refused; the windows a
  look read are burned for every later claim (temporal exposure, provider-independent: another provider of the same
  window is the same exposure). Windows must lie inside E and the registered embargo must cover the protocol's
  horizons (``confirmatory_spans.embargo_covers``).
* Approval: an explicit operator action with a FRESH password + TOTP (the route refuses the reauth window).
* Effect: OD-G4C-3, a pass makes a version ELIGIBLE for formal PAPER only after every other gate and the operator's
  approval through ``factory/promotion``; it never promotes, never lifts a lock and never enables DEMO.

Activation (R013 final readiness, 2026-12-14): the binding is neither a code constant flipped by an agent nor a
setting. It is the OPERATOR's activation record (kind ``research_g4c_activation``), written only through the
authenticated route with a FRESH password + TOTP, naming the pinned statistical acceptance evidence
(``ACCEPTANCE_EVIDENCE`` / ``ACCEPTANCE_SHA256``) and this rule (``FORMAT`` + ``HAC_METHOD``). Without it every
decision is ``advisory`` and no look may be claimed (a confirmatory span is never consumed for an advisory result).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from statistics import NormalDist
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.permissions import Permission
from maq_api.services import config_versions as cv

from . import confirmatory_spans as cs

FORMAT: Final = "techi-g4c/1"
KIND: Final = "research_confirmatory_claim"
ACTIVATION_KIND: Final = "research_g4c_activation"
ACTIVATION_KEY: Final = "g4c"
#: the reviewed statistical acceptance an activation must name (bounded Monte Carlo of 2026-12-14)
ACCEPTANCE_EVIDENCE: Final = "docs/evidence/g4c/G4C_SIMULATION_2026-12-14.json"
ACCEPTANCE_SHA256: Final = "a7ac9b28a925c7099c18386127e42e047505e627caa8b0b934ed4c7d5a196a67"
LIFETIME_ALPHA: Final = 0.05
DSR_THRESHOLD: Final = 0.95  # the G4 threshold, unchanged
MIN_T: Final = 100  # minimum observations of the primary endpoint
STATUSES: Final = ("draft", "registered", "approved", "looking", "evaluated", "cancelled", "failed")
COUNTED: Final = frozenset({"approved", "looking", "evaluated", "failed"})  # + cancelled after approval
ENDPOINTS: Final = ("mean_r_per_event", "mean_daily_return")
_HEX64: Final = re.compile(r"[0-9a-f]{64}")
_N: Final = NormalDist()


class ConfirmatoryError(cv.VersionError):
    pass


def _refuse(code: str, message: str, field: str | None = None, status: int = 422) -> ConfirmatoryError:
    return ConfirmatoryError(status, code, message, field)


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


# ============================================================================ statistics (pure)
def alpha_for_family(k: int) -> float:
    """alpha_k = 0.05 * 6 / (pi^2 k^2): sum over k >= 1 is exactly 0.05 (lifetime spending)."""
    if k < 1:
        raise ValueError("family index starts at 1")
    return LIFETIME_ALPHA * 6.0 / (math.pi**2 * k * k)


def nw_lag(t: int) -> int:
    """Newey-West automatic lag floor(4 (T/100)^(2/9))."""
    return max(1, math.floor(4.0 * float((t / 100.0) ** (2.0 / 9.0))))


def _autocov(x: Sequence[float], mean: float, lag: int) -> float:
    n = len(x)
    return sum((x[i] - mean) * (x[i - lag] - mean) for i in range(lag, n)) / n


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction of the regularized incomplete beta (Lentz)."""
    tiny, qab, qap, qam = 1e-300, a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c if abs(1.0 + aa / c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c if abs(1.0 + aa / c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return h


def student_sf(t_stat: float, df: float) -> float:
    """One-sided upper tail P(T_df > t) of Student's t (regularized incomplete beta)."""
    if t_stat == 0:
        return 0.5
    x = df / (df + t_stat * t_stat)
    if x <= 0.0:  # |t| beyond floating range: the tail is 0 (or 1)
        return 0.0 if t_stat > 0 else 1.0
    if x >= 1.0:
        return 0.5
    a, b = df / 2.0, 0.5
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    ib = front * _betacf(a, b, x) / a if x < (a + 1) / (a + b + 2) else 1.0 - front * _betacf(b, a, 1 - x) / b
    tail = 0.5 * ib  # P(|T| > |t|) / 2
    return tail if t_stat >= 0 else 1.0 - tail


#: techi-g4c-hac/2 (simulation-driven correction 2026-12-14, G4C_STATISTICAL_ACCEPTANCE.md): plain Newey-West with the
#: automatic lag and a normal reference over-rejected (iid T=256: 3.7 % at alpha 3.0 %; AR(0.3): lifetime FWER 9.5 %).
#: Now: AR(1) pre-whitening with Kendall's bias correction (Andrews & Monahan 1992), Bartlett/Newey-West on the
#: pre-whitened residuals, re-coloured; never below the plain variance (negative autocorrelation never helps);
#: Student-t (df = T - 1) reference; T_eff = T * gamma0 / LRV so the DSR and the HAC test share one variance.
HAC_METHOD: Final = ("techi-g4c-hac/2: max of the AR(1) pre-whitened Newey-West p (Kendall bias correction, "
                     "Student-t df=T-1) and the batch-means p (B=max(8, floor(sqrt T)), Student-t df=B-1)")
PHI_CAP: Final = 0.97


def hac_t(x: Sequence[float]) -> dict[str, float]:
    """Mean, long-run variance (``HAC_METHOD``), t statistic, one-sided p (H1: mean > 0) and T_eff."""
    t = len(x)
    if t < 3:
        raise ValueError("at least three observations")
    mean = statistics.fmean(x)
    d = [v - mean for v in x]
    g0 = sum(v * v for v in d) / t
    phi = sum(d[i] * d[i - 1] for i in range(1, t)) / (g0 * t) if g0 > 0 else 0.0
    phi = max(-PHI_CAP, min(PHI_CAP, phi + (1 + 3 * phi) / t))  # Kendall (1954) small-sample bias correction
    e = [d[i] - phi * d[i - 1] for i in range(1, t)]
    n = len(e)
    em = statistics.fmean(e)
    lag = nw_lag(t)
    ge = [sum((e[i] - em) * (e[i - j] - em) for i in range(j, n)) / n for j in range(lag + 1)]
    lrv_e = ge[0] + 2 * sum((1 - j / (lag + 1)) * ge[j] for j in range(1, lag + 1))
    lrv = max(lrv_e / (1 - phi) ** 2, g0, 1e-300)
    stat = mean / math.sqrt(lrv / t)
    bm = batch_means_t(x)
    p_hac = student_sf(stat, t - 1)
    return {"mean": mean, "lrv": lrv, "t_stat": stat, "p_hac": p_hac, "p_batch_means": bm["p"],
            "batches": bm["batches"], "p_one_sided": max(p_hac, bm["p"]), "lag": lag,
            "phi": phi, "t": t, "t_eff": t * g0 / lrv if lrv > 0 else float(t)}  # fmt: skip


def batch_means_t(x: Sequence[float]) -> dict[str, float]:
    """Non-overlapping batch means: B = max(8, floor(sqrt(T))) batches, t with B - 1 degrees of freedom (the leading
    partial batch is dropped). Robust to short-range dependence of unknown form; the binding p is the LARGER of this
    and the pre-whitened HAC p (both must reject)."""
    t = len(x)
    b = max(8, math.isqrt(t))
    size = t // b
    if size < 1:
        return {"p": 1.0, "batches": 0}
    start = t - b * size
    means = [statistics.fmean(x[start + i * size : start + (i + 1) * size]) for i in range(b)]
    sd = statistics.stdev(means)
    if sd <= 0:
        return {"p": 0.0 if statistics.fmean(means) > 0 else 1.0, "batches": b}
    return {"p": student_sf(statistics.fmean(means) / (sd / math.sqrt(b)), b - 1), "batches": b}


def expected_max(n: int) -> float:
    """E[max of n iid standard normals] (Bailey-Lopez de Prado approximation); 0 for n = 1."""
    if n < 1:
        raise ValueError("n >= 1")
    if n == 1:
        return 0.0
    g = 0.5772156649015329
    return (1 - g) * _N.inv_cdf(1 - 1 / n) + g * _N.inv_cdf(1 - 1 / (n * math.e))


def moments(x: Sequence[float]) -> tuple[float, float, float]:
    """(Sharpe per observation, skewness, RAW kurtosis = 3 for normal)."""
    mean = statistics.fmean(x)
    sd = statistics.pstdev(x)
    if sd <= 0:
        raise ValueError("no variance")
    z = [(v - mean) / sd for v in x]
    return mean / sd, statistics.fmean(v**3 for v in z), statistics.fmean(v**4 for v in z)


def dsr_conf(x: Sequence[float], n_conf: int) -> dict[str, float]:
    """Deflated Sharpe at the cumulative N_conf with V = 1 / T_eff (zero-skill sampling variance)."""
    sr, skew, kurt = moments(x)
    h = hac_t(x)
    t_eff = h["t_eff"]
    sr0 = math.sqrt(1.0 / t_eff) * expected_max(max(1, n_conf))
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    dsr = 0.0 if denom <= 0 or t_eff < 2 else _N.cdf((sr - sr0) * math.sqrt(t_eff - 1) / math.sqrt(denom))
    return {"sr": sr, "sr0": sr0, "skew": skew, "kurtosis": kurt, "t": len(x), "t_eff": t_eff, "dsr": dsr}


def decide(x: Sequence[float], *, n_conf: int, family_index: int, family_size: int,
           min_t: int = MIN_T, binding: bool = False) -> dict[str, Any]:  # fmt: skip
    """The G4-C decision of one primary endpoint (positive direction). BOTH the DSR and the HAC test must pass."""
    if family_size < 1 or n_conf < 1:
        raise ValueError("family size and N_conf >= 1")
    alpha = alpha_for_family(family_index) / family_size
    if len(x) < min_t:
        return {"decision": "fail", "reason": "sample_below_minimum", "t": len(x), "min_t": min_t, "alpha": alpha}
    d = dsr_conf(x, n_conf)
    h = hac_t(x)
    checks = {"direction": h["mean"] > 0, "dsr": d["dsr"] >= DSR_THRESHOLD, "hac": h["p_one_sided"] <= alpha}
    return {"decision": "pass" if all(checks.values()) else "fail", "checks": checks, "alpha": alpha,
            "family_alpha": alpha_for_family(family_index), "n_conf": n_conf, **d,
            "hac_t": h["t_stat"], "hac_p": h["p_one_sided"], "nw_lag": h["lag"], "ar1_phi": h["phi"],
            "hac_method": HAC_METHOD,
            "binding": binding, "status": "binding" if binding else "advisory"}  # fmt: skip


# ============================================================================ storage (config_versions)
def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("format") != FORMAT or content.get("status") not in STATUSES:
        raise _refuse("invalid_claim", f"format {FORMAT} and a known status")
    if content["status"] != "draft" and not content.get("preregistration_sha256"):
        raise _refuse("invalid_claim", "a registered claim carries its sealed pre-registration")
    return dict(content)


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="G4-C confirmatory claims",
                               permission=Permission.OPERATE))  # fmt: skip


def _validate_activation(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("format") != FORMAT or content.get("status") not in ("active", "inactive"):
        raise _refuse("invalid_activation", "format and status")
    if content["status"] == "active" and (content.get("acceptance_sha256") != ACCEPTANCE_SHA256
                                          or content.get("hac_method") != HAC_METHOD):  # fmt: skip
        raise _refuse("acceptance_mismatch", "an activation names the pinned acceptance evidence and HAC method")
    return dict(content)


ACTIVATION_SPEC = cv.register(cv.KindSpec(ACTIVATION_KIND, mode="library", validate=_validate_activation,
                                          label="G4-C activation", permission=Permission.OPERATE))  # fmt: skip


def activation(session: Session) -> dict[str, Any] | None:
    version = cv.latest_version(session, ACTIVATION_KIND, ACTIVATION_KEY)
    return None if version == 0 else dict(cv.get_version(session, ACTIVATION_KIND, ACTIVATION_KEY, version).content)


def binding_active(session: Session) -> bool:
    """True only with the operator's current activation of THIS rule and THIS acceptance evidence."""
    act = activation(session)
    return bool(act and act["status"] == "active" and act.get("acceptance_sha256") == ACCEPTANCE_SHA256
                and act.get("rule") == FORMAT and act.get("hac_method") == HAC_METHOD)  # fmt: skip


def set_activation(session: Session, actor: str, action: str, *, fresh_reauth: bool,
                   note: str = "") -> dict[str, Any]:  # fmt: skip
    """``activate`` needs a FRESH password + TOTP (an approval: the reauth window never covers it); ``deactivate``
    (risk-reducing) is allowed inside the window. Both are new immutable versions with the actor and time."""
    current = activation(session)
    now = datetime.now(UTC).isoformat()
    if action == "activate":
        if not fresh_reauth:
            raise _refuse("fresh_reauth_required", "activation needs a fresh password + TOTP", status=403)
        if current and current["status"] == "active":
            raise _refuse("already_active", "G4-C is already active", status=409)
        content = {"format": FORMAT, "status": "active", "rule": FORMAT, "hac_method": HAC_METHOD,
                   "acceptance_evidence": ACCEPTANCE_EVIDENCE, "acceptance_sha256": ACCEPTANCE_SHA256,
                   "dsr_threshold": DSR_THRESHOLD, "lifetime_alpha": LIFETIME_ALPHA,
                   "effect": "OD-G4C-3: a pass makes a version eligible for formal PAPER only after every other gate "
                             "and the operator's approval; never promotion, DEMO or a lock change",
                   "activated_at": now, "activated_by": actor, "note": note[:300]}  # fmt: skip
    elif action == "deactivate":
        if not current or current["status"] != "active":
            raise _refuse("not_active", "G4-C is not active", status=409)
        content = {**current, "status": "inactive", "deactivated_at": now, "deactivated_by": actor,
                   "note": note[:300]}  # fmt: skip
    else:
        raise _refuse("invalid_action", "action: activate or deactivate", "action")
    version = cv.latest_version(session, ACTIVATION_KIND, ACTIVATION_KEY)
    cv.propose(session, actor, ACTIVATION_KIND, ACTIVATION_KEY, content, base_version=version or None,
               note=f"G4-C {action}")  # fmt: skip
    return content


def latest(session: Session, key: str) -> tuple[int, dict[str, Any]]:
    version = cv.latest_version(session, KIND, key)
    if version == 0:
        raise _refuse("unknown_claim", f"no confirmatory claim {key}", status=404)
    return version, dict(cv.get_version(session, KIND, key, version).content)


def claims(session: Session) -> list[dict[str, Any]]:
    return [{**cv.get_version(session, KIND, d["key"], d["latest_version"]).content, "key": d["key"]}
            for d in cv.documents(session, KIND)]  # fmt: skip


def is_counted(content: Mapping[str, Any]) -> bool:
    return content["status"] in COUNTED or (content["status"] == "cancelled" and bool(content.get("approved_at")))


def _control_counted(control: Mapping[str, Any]) -> bool:
    """OD-G4C-2: excluded ONLY when fixed, unable to influence selection and offering no acceptance route."""
    return not (control.get("fixed") is True and control.get("influences_selection") is False
                and control.get("acceptance_route") is False)  # fmt: skip


def _units(content: Mapping[str, Any]) -> int:
    return 1 + sum(1 for c in content.get("null_controls") or [] if _control_counted(c))


def ledger(session: Session) -> dict[str, Any]:
    """N_conf (cumulative, never reset), the families in order of first approval and the burned windows."""
    rows = claims(session)
    counted = [c for c in rows if is_counted(c)]
    families: dict[str, dict[str, Any]] = {}
    for c in sorted(counted, key=lambda c: (c["approved_at"], c["key"])):
        fam = families.setdefault(c["family"], {"family": c["family"], "first_approved_at": c["approved_at"],
                                                "members": [], "units": 0})  # fmt: skip
        fam["members"].append(c["key"])
        fam["units"] += _units(c)
    ordered = sorted(families.values(), key=lambda f: (f["first_approved_at"], f["family"]))
    for i, fam in enumerate(ordered, start=1):
        fam["index"], fam["alpha"] = i, alpha_for_family(i)
    burned = [w | {"claim": c["key"]} for c in rows if c.get("look_claimed_at") for w in c["windows"]]
    n_conf = sum(_units(c) for c in counted)
    return {"format": FORMAT, "n_conf": n_conf, "claims_counted": len(counted), "families": ordered,
            "alpha_spent": round(sum(f["alpha"] for f in ordered), 10), "lifetime_alpha": LIFETIME_ALPHA,
            "burned_windows": burned, "binding_active": binding_active(session),
            "confirm_register_sha256": cs.REGISTER_SHA256,
            "rule": "N_conf never resets; cancelled or failed claims after approval stay counted"}  # fmt: skip


def family_index(session: Session, family: str) -> int | None:
    return next((f["index"] for f in ledger(session)["families"] if f["family"] == family), None)


def _overlaps(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return cs._aware(a["start"]) < cs._aware(b["end"]) and cs._aware(b["start"]) < cs._aware(a["end"])


# ============================================================================ lifecycle
def _check_body(session: Session, body: Mapping[str, Any]) -> dict[str, Any]:
    def need(cond: bool, field: str, msg: str) -> None:
        if not cond:
            raise _refuse("invalid_claim", f"{field}: {msg}", field)

    hypothesis = str(body.get("hypothesis") or "").strip()
    need(20 <= len(hypothesis) <= 2000, "hypothesis", "20-2000 characters")
    family = str(body.get("family") or "")
    need(bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{2,62}", family)), "family", "a family id [a-z0-9-]")
    for f in ("strategy_version", "parameters_sha256", "cost_model_sha256"):
        need(bool(_HEX64.fullmatch(str(body.get(f) or ""))), f, "a sha256")
    endpoint = body.get("primary_endpoint") or {}
    need(endpoint.get("statistic") in ENDPOINTS and endpoint.get("direction") == "positive", "primary_endpoint",
         f"statistic one of {ENDPOINTS}, direction positive")  # fmt: skip
    min_t = int(endpoint.get("min_t") or MIN_T)
    need(min_t >= MIN_T, "primary_endpoint.min_t", f">= {MIN_T}")
    horizons = body.get("horizons") or {}
    look_back: Any = horizons.get("lookback_sessions")
    hold: Any = horizons.get("holding_sessions")
    need(isinstance(look_back, int) and isinstance(hold, (int, float)), "horizons",
         "lookback_sessions (int) and holding_sessions")  # fmt: skip
    if not cs.embargo_covers(int(look_back), float(hold)):
        raise _refuse("embargo_too_short", f"the protocol needs {cs.embargo_days(int(look_back), float(hold))} days "
                      "of embargo; the registered embargo is shorter", "horizons")  # fmt: skip
    if cs.released():
        raise _refuse("span_released", "the span E was consumed and released to development (OD-DATA-4)", "windows")
    windows: Any = body.get("windows")
    need(isinstance(windows, list) and 1 <= len(windows) <= 8, "windows", "1-8 windows inside E")
    clean = []
    for i, w in enumerate(windows):
        found = cs.classify(w["start"], w["end"])
        if found["class"] != "E":
            raise _refuse("window_outside_e", f"windows.{i}: inside the confirmatory span E only", f"windows.{i}")
        clean.append({"start": cs._aware(w["start"]).isoformat(), "end": cs._aware(w["end"]).isoformat()})
    for i, w in enumerate(clean):
        for b in ledger(session)["burned_windows"]:
            if _overlaps(w, b):
                raise _refuse("window_burned", f"windows.{i} overlaps a window already read by {b['claim']}",
                              f"windows.{i}")  # fmt: skip
    controls = body.get("null_controls") or []
    need(isinstance(controls, list) and len(controls) <= 8, "null_controls", "at most 8")
    data = body.get("data") or {}
    need(bool(data.get("source")) and bool(data.get("dataset_id")), "data", "source and dataset_id (frozen)")
    return {"hypothesis": hypothesis, "family": family, "strategy_version": body["strategy_version"],
            "parameters_sha256": body["parameters_sha256"], "cost_model_sha256": body["cost_model_sha256"],
            "primary_endpoint": {"statistic": endpoint["statistic"], "direction": "positive", "min_t": min_t},
            "horizons": {"lookback_sessions": int(look_back), "holding_sessions": float(hold)},
            "windows": clean, "null_controls": [dict(c) for c in controls],
            "data": {"source": str(data["source"]), "dataset_id": str(data["dataset_id"])},
            "mechanism": str(body.get("mechanism") or "")[:500]}  # fmt: skip


def create(session: Session, actor: str, body: Mapping[str, Any]) -> dict[str, Any]:
    fields = _check_body(session, body)
    content = {"format": FORMAT, "status": "draft", **fields, "created_at": datetime.now(UTC).isoformat(),
               "created_by": actor}  # fmt: skip
    key = f"g4c-{cv.document_count(session, KIND) + 1:04d}"
    cv.propose(session, actor, KIND, key, content, note="confirmatory claim drafted")
    return {"key": key, **content}


def _frozen(content: Mapping[str, Any]) -> dict[str, Any]:
    keys = ("hypothesis", "family", "strategy_version", "parameters_sha256", "cost_model_sha256", "primary_endpoint",
            "horizons", "windows", "null_controls", "data", "mechanism")  # fmt: skip
    return {"format": FORMAT, "confirm_register_sha256": cs.REGISTER_SHA256, **{k: content[k] for k in keys}}


def act(session: Session, actor: str, key: str, action: str, *, fresh_reauth: bool = False) -> dict[str, Any]:
    """``register`` (draft -> registered: the pre-registration is sealed), ``approve`` (registered -> approved, FRESH
    reauth: counted in N_conf from now; seals the family), ``cancel`` (counted if it was approved)."""
    version, content = latest(session, key)
    now = datetime.now(UTC).isoformat()
    if action == "register":
        if content["status"] != "draft":
            raise _refuse("invalid_state", f"register needs a draft ({content['status']})", status=409)
        _check_body(session, content)  # re-checked: burned windows may have changed
        sealed = _frozen(content)
        content.update(status="registered", registered_at=now, preregistration=sealed,
                       preregistration_sha256=hashlib.sha256(canonical(sealed)).hexdigest())  # fmt: skip
    elif action == "approve":
        if not fresh_reauth:
            raise _refuse("fresh_reauth_required", "approval needs a fresh password + TOTP", status=403)
        if content["status"] != "registered":
            raise _refuse("invalid_state", f"approve needs a registered claim ({content['status']})", status=409)
        if hashlib.sha256(canonical(_frozen(content))).hexdigest() != content["preregistration_sha256"]:
            raise _refuse("preregistration_changed", "the sealed pre-registration does not match", status=409)
        _check_body(session, content)
        fam = next((f for f in ledger(session)["families"] if f["family"] == content["family"]), None)
        if fam is not None and any(c.get("look_claimed_at") for c in claims(session) if c["key"] in fam["members"]):
            raise _refuse("family_sealed", "the family already had a look: a new hypothesis is a new family",
                          status=409)  # fmt: skip
        content.update(status="approved", approved_at=now, approved_by=actor)
    elif action == "cancel":
        if content["status"] not in ("draft", "registered", "approved"):
            raise _refuse("invalid_state", f"cancel needs a draft, registered or approved claim ({content['status']})",
                          status=409)  # fmt: skip
        content.update(status="cancelled", cancelled_at=now)
    else:
        raise _refuse("invalid_action", "action: register, approve or cancel", "action")
    cv.propose(session, actor, KIND, key, content, base_version=version, note=f"confirmatory claim {action}")
    return {"key": key, **content}


def claim_look(session: Session, actor: str, key: str, *, execution: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """ONE look: approved -> looking, committed by the caller BEFORE any E observation is read. Refused when the
    claim was already looked at, its windows were burned meanwhile, or the binding is inactive and ``advisory`` was
    not accepted by the caller (the result is recorded either way). v03.21.2: ``execution`` is the operator's immutable
    execution authorization (``confirmatory_exec``), written in the SAME version as the consumption."""
    version, content = latest(session, key)
    if content.get("look_claimed_at"):
        raise _refuse("already_looked", "one look per claim", status=409)
    if content["status"] != "approved":
        raise _refuse("invalid_state", f"a look needs an approved claim ({content['status']})", status=409)
    if not binding_active(session):  # E is never consumed for an advisory result
        raise _refuse("g4c_not_active", "a confirmatory look needs the operator's G4-C activation", status=409)
    for w in content["windows"]:
        cs.assert_access(w["start"], w["end"], purpose="confirmatory", claim_id=key)
        for b in ledger(session)["burned_windows"]:
            if _overlaps(w, b):
                raise _refuse("window_burned", f"a window was already read by {b['claim']}", status=409)
    content.update(status="looking", look_claimed_at=datetime.now(UTC).isoformat(), look_claimed_by=actor)
    if execution is not None:
        content["execution"] = dict(execution)
    cv.propose(session, actor, KIND, key, content, base_version=version, note="confirmatory look claimed")
    return {"key": key, **content}


def record_result(session: Session, actor: str | None, key: str, endpoint_values: Sequence[float] | None, *,
                  failure: str | None = None, verdict: str | None = None, evidence: Mapping[str, Any] | None = None,
                  execution: Mapping[str, Any] | None = None, system: bool = False) -> dict[str, Any]:  # fmt: skip
    """The outcome of the claimed look (or its technical failure: counted, never retried as a new look).
    v03.21.2: ``verdict`` (``inconclusive`` / ``failed_technical`` for a failure; a decision is ``pass`` / ``fail``),
    the sealed result's ``evidence`` reference and the final ``execution`` block; ``system`` = the research worker."""
    version, content = latest(session, key)
    if content["status"] != "looking":
        raise _refuse("invalid_state", f"a result needs a claimed look ({content['status']})", status=409)
    if execution is not None:
        content["execution"] = dict(execution)
    if evidence is not None:
        content["evidence"] = dict(evidence)
    if failure is not None or endpoint_values is None:
        content.update(status="failed", failure=str(failure or "no result")[:300],
                       verdict=verdict if verdict in ("inconclusive", "failed_technical") else "failed_technical",
                       finished_at=datetime.now(UTC).isoformat())  # fmt: skip
    else:
        led = ledger(session)
        from . import ledger_floor

        if ledger_floor.regressions({"n_sel": 10**9, "n_raw": 10**9, "components": dict(ledger_floor.floor()["components"])},
                                    n_conf=led["n_conf"]):  # fmt: skip
            raise _refuse("ledger_regressed", "N_conf is below the recorded floor: restore the claims first", status=409)
        idx = family_index(session, content["family"])
        fam = next(f for f in led["families"] if f["family"] == content["family"])
        binding = binding_active(session)
        result = decide(list(endpoint_values), n_conf=led["n_conf"], family_index=int(idx or 1),
                        family_size=fam["units"], min_t=content["primary_endpoint"]["min_t"], binding=binding)  # fmt: skip
        content.update(status="evaluated", result=result, finished_at=datetime.now(UTC).isoformat(),
                       verdict=result["decision"],
                       effect="eligible for formal PAPER only after every other gate and operator approval (OD-G4C-3)"
                       if result["decision"] == "pass" and binding else "none")  # fmt: skip
    cv.propose(session, actor, KIND, key, content, base_version=version, note=f"confirmatory result {content['status']}",
               system=system)  # fmt: skip
    return {"key": key, **content}
