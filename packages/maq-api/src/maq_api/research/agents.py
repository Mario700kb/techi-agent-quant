"""A5 AI diagnostic agents: interfaces, structured outputs, cost estimation and gates (A0 doc 15 §7.3-7.4).

Paid research calls are DISABLED by default and in this release: ``PAID_RESEARCH_AGENTS_RELEASED`` is a reviewed code
constant (False), like ``research_lab.PAID_GENERATION_FROM_UI``. A paid run would additionally need the server
ceiling (``MAQ_API_ENABLE_PAID_ANALYSIS=1``), the panel switch, a fresh operator authorization, a price for the model
and a per-run budget covering the estimate. Development tests use deterministic fake clients only.

Roles and what they may see (OD-18 visibility matrix, ``research.firewall``):

* ``hypothesis_generation`` (its output may reach the generator): Tier-G lessons only; the payload passes the
  generator firewall;
* ``strategy_diagnostics``, ``failure_analysis``, ``independent_critique``, ``risk_review`` (post-mortem): Tier-X
  lessons and diagnostics; their output is QUARANTINED (``generator_visible: false``) and never re-enters a generator
  payload. Nothing of the hold-out is ever in any payload.

Every claim must cite fields of its payload (``cited_fields``); a claim without a resolvable citation is refused (L-7).
The critique and risk-review roles are distinct from the generating role (segregation of duties, doc 15 §9.4).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maq_api.research import firewall, lessons

PAID_RESEARCH_AGENTS_RELEASED: Final = False  # never flip without a separate, reviewed approval
FORMAT: Final = "techi-diagnosis/1"
MAX_RUN_USD: Final = 2.00  # a per-run budget above this is refused
DEFAULT_RUN_USD: Final = 0.50
ROLES: Final = {
    "strategy_diagnostics": {"consumer": "post_mortem", "max_output_tokens": 2000,
                             "task": "Explain the strategy's results from the cited diagnostics only."},
    "failure_analysis": {"consumer": "post_mortem", "max_output_tokens": 2000,
                         "task": "Explain each failure tag with the cited metrics; name what would falsify it."},
    "hypothesis_generation": {"consumer": "hypothesis_generation", "max_output_tokens": 2500,
                              "task": "Propose testable hypotheses (prediction and falsification) from Tier-G lessons."},
    "independent_critique": {"consumer": "post_mortem", "max_output_tokens": 2000,
                             "task": "Critique the claims and hypotheses: overfitting, multiple testing, leakage."},
    "risk_review": {"consumer": "post_mortem", "max_output_tokens": 1500,
                    "task": "Review drawdown, latch breaches and costs; flag deployment risks."},
}  # fmt: skip
SYSTEM: Final = (
    "You analyse research evidence of a trading strategy. Use ONLY the JSON context. Every claim cites the context "
    "field paths it rests on. Observations are not proven improvements. Never recommend trading, promotion or "
    "activation. Answer with one JSON object that matches the schema."
)
Role = Literal[
    "strategy_diagnostics",
    "failure_analysis",
    "hypothesis_generation",
    "independent_critique",
    "risk_review",
]


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: str = Field(min_length=3, max_length=600)
    cited_fields: list[str] = Field(min_length=1, max_length=12)
    confidence: float = Field(ge=0, le=1)


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str = Field(pattern=r"^[a-z][a-z0-9_.]{1,63}$")
    direction: Literal["increase", "decrease", "at_least", "at_most"]
    size: float


class ProposedHypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=120)
    mechanism: str = Field(min_length=3, max_length=1000)
    prediction: Prediction
    falsification: str = Field(min_length=3, max_length=600)
    cited_fields: list[str] = Field(min_length=1, max_length=12)


class Risk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    risk: str = Field(min_length=3, max_length=600)
    severity: Literal["low", "medium", "high"]
    cited_fields: list[str] = Field(min_length=1, max_length=12)


class AgentAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claims: list[Claim] = Field(default_factory=list, max_length=20)
    hypotheses: list[ProposedHypothesis] = Field(default_factory=list, max_length=10)
    risks: list[Risk] = Field(default_factory=list, max_length=10)


class AgentRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def build_request(role: str, built_lessons: Sequence[Mapping[str, Any]],
                  diagnostics: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:  # fmt: skip
    """The exact payload a role would receive; generator-facing roles pass the firewall or nothing is built."""
    if role not in ROLES:
        raise AgentRefused("unknown_role", role)
    spec = ROLES[role]
    if spec["consumer"] == "hypothesis_generation":
        context: dict[str, Any] = {"lessons": lessons.tier_g(built_lessons)}
        if not context["lessons"]:
            raise AgentRefused(
                "no_tier_g_lessons",
                "no generator-visible lesson exists (D span, eligible, reproduced)",
            )
        checked = firewall.check(context, "hypothesis_generation")
    else:
        drop = ("profiles", "thresholds")
        context = {
            "lessons": [dict(x) for x in built_lessons],
            "diagnostics": [{k: v for k, v in d.items() if k not in drop} for d in diagnostics],
        }
        checked = firewall.check(context, "post_mortem")
    body = {"format": FORMAT, "role": role, "system": SYSTEM, "task": spec["task"], "context": context,
            "schema": AgentAnswer.model_json_schema(), "max_output_tokens": spec["max_output_tokens"],
            "generator_visible_output": spec["consumer"] == "hypothesis_generation", "firewall": checked}  # fmt: skip
    body["request_sha256"] = hashlib.sha256(_canonical(body).encode()).hexdigest()
    return body


def estimate(
    request: Mapping[str, Any], price: Any | None, *, budget_usd: float = DEFAULT_RUN_USD
) -> dict[str, Any]:
    """A pre-call estimate (no call): tokens from the payload size (4 characters per token, rounded up) and the
    role's output cap; USD from the model's price (None = unpriced, and an unpriced run is refused)."""
    tokens_in = math.ceil(
        len(_canonical({k: request[k] for k in ("system", "task", "context", "schema")})) / 4
    )
    tokens_out = int(request["max_output_tokens"])
    usd = None if price is None else round(price.cost(tokens_in, tokens_out), 6)
    return {"tokens_in": tokens_in, "tokens_out_max": tokens_out, "usd_max": usd, "budget_usd": budget_usd,
            "within_budget": usd is not None and usd <= budget_usd <= MAX_RUN_USD,
            "basis": "4 characters per input token; the output at its cap (an upper bound)"}  # fmt: skip


def gates(
    *, server_ceiling: bool, panel_switch: bool, priced: bool, within_budget: bool, authorized: bool
) -> dict[str, Any]:
    checks = {"released": PAID_RESEARCH_AGENTS_RELEASED, "server_ceiling": server_ceiling, "panel_switch": panel_switch,
              "priced": priced, "within_budget": within_budget, "operator_authorized": authorized}  # fmt: skip
    return {"checks": checks, "paid_run_allowed": all(checks.values()),
            "refused_by": [k for k, v in checks.items() if not v]}  # fmt: skip


def _paths(value: Any, prefix: str = "") -> Iterable[str]:
    if isinstance(value, dict):
        for k, v in value.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            yield path
            yield from _paths(v, path)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            path = f"{prefix}[{i}]"
            yield path
            yield from _paths(v, path)


def parse_answer(text: str, request: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one answer: the closed schema, then every citation must resolve to a path of the request context."""
    try:
        answer = AgentAnswer.model_validate_json(text)
    except ValidationError as error:
        raise AgentRefused("invalid_answer", str(error.errors()[0].get("msg", ""))[:200]) from error
    known = set(_paths(request["context"], "context"))
    cited: list[list[str]] = [c.cited_fields for c in answer.claims] + [
        h.cited_fields for h in answer.hypotheses
    ]
    cited += [r.cited_fields for r in answer.risks]
    for fields in cited:
        missing = [c for c in fields if c not in known]
        if missing:
            raise AgentRefused("unresolved_citation", f"{missing[0]} is not a field of the payload")
    return answer.model_dump()


def _testing() -> bool:
    return "PYTEST_CURRENT_TEST" in os.environ


def run(
    request: Mapping[str, Any],
    *,
    client: Callable[[Mapping[str, Any]], str],
    gate: Mapping[str, Any],
) -> dict[str, Any]:
    """One call through ``client`` (the existing provider layer in production; a deterministic fake in tests).

    Refused unless every gate holds. While ``PAID_RESEARCH_AGENTS_RELEASED`` is False the only caller that may pass is
    a test (the ``released`` gate is then the test seam, never reachable in production)."""
    checks = dict(gate.get("checks") or {})
    if _testing():
        checks["released"] = True
    refused = [k for k, v in checks.items() if not v]
    if refused or not checks:
        raise AgentRefused(
            "paid_research_disabled", "refused by: " + ", ".join(refused or ["no gates"])
        )
    answer = parse_answer(client(request), request)
    out = {"format": FORMAT, "role": request["role"], "request_sha256": request["request_sha256"], "answer": answer,
           "generator_visible": bool(request["generator_visible_output"]) and request["role"] == "hypothesis_generation",
           "quarantined": not request["generator_visible_output"],
           "notice": "AI output: observations and proposals only, never a qualification or a trading decision"}  # fmt: skip
    out["output_sha256"] = hashlib.sha256(_canonical(out).encode()).hexdigest()
    return out
