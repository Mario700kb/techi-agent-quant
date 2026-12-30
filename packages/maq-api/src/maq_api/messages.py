"""Server message codes (v03.4.7): user-facing text the API writes at request time, as a stable code
plus structured parameters next to the unchanged English text.

A response field ``x`` that carries such a message gets an ADDITIVE sibling ``x_msg``:
``{"code": "router.account_demo", "params": {"server": "Test-Demo"}}``. ``x`` itself stays the English
text (rendered from the same template, byte for byte what the API sent before), so older clients keep
working. A parameter is a string, a number or a nested message ``{"code", "params"}`` (rendered in its
place). The dashboard looks the code up in ``dashboard/src/api/serverMessages.json`` (generated from
:data:`TEMPLATES` by ``tests/test_server_messages.py``) and translates the English template: its
dictionary key IS the English template with ``{placeholders}``.

Rules: a code never changes its meaning; a new wording is a new code (or the same code with the same
placeholders); never put a login, a secret or a path in a parameter.
"""

from __future__ import annotations

import string
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, TypedDict, Union


class MessageRef(TypedDict):
    code: str
    params: dict[str, Param]


Param = Union[str, int, float, MessageRef]  # noqa: UP007 - a recursive alias needs Union here

_TEMPLATES: dict[str, str] = {
    # ----------------------------------------------------------------- research: objective check and rule screen
    "objective.hold_contradiction": "the objective asks to hold at least {low} and at most {high} minutes",
    "objective.hold_above_bounds": "the objective asks to hold at least {asked} minutes; this style and timeframe allow at "
                                   "most {allowed}",
    "objective.hold_below_bounds": "the objective asks to close within {asked} minutes; the shortest time limit of this "
                                   "style and timeframe is {allowed}",
    "objective.stop_above_bounds": "the objective asks for a stop of {asked} ATR or wider; at most {allowed} is allowed",
    "objective.more_ideas_than_slots": "the objective asks for {asked} ideas; the campaign has room for {allowed}",
    "objective.move_rarely_reaches_cost_multiple": "the objective asks for a move of {asked} times the cost; the typical "
                                                   "move over {minutes} minutes is {typical} times the cost, so more "
                                                   "than half of the periods stay below it",
    "objective.cost_heavy": "over {minutes} minutes the round trip costs {share}% of the typical move ({stress}% under "
                            "stress)",
    "screen.too_few_signals": "its entry rule is true on {signals} bars of the development window; {needed} trades are "
                              "needed",
    "screen.same_trades": "the same signals and rules as {version}, tested on this dataset under the same "
                          "conditions",
    "screen.few_trades_likely": "{signals} signals, but only {without_overlap} if every trade lasts its whole time limit; "
                                "{needed} trades are needed",
    "screen.repeats_signals": "{share}% of its signals are those of {version} (by chance: {chance}%)",
    "screen.cost_heavy": "over {minutes} minutes the round trip costs {share}% of the typical move",
    "screen.not_checked": "the rule screen could not read it: {reason}",
    "knowledge.family_closed": "closed family on {timeframe} ({decision}): {family}. A new test needs a reason why it is "
                               "different",
    "knowledge.family_near": "close to an ended family on {timeframe} ({decision}): {family}. This kind of entry covers more: check "
                             "whether it is the same rule",
    "knowledge.family_parked_near": "close to a parked family on {timeframe} ({decision}): {family}. Check whether it is the same rule",
    "knowledge.family_parked": "parked family on {timeframe} ({decision}): {family}",
    "knowledge.earlier_studies": "{count} recorded studies tested the entry idea of {version} on {timeframe}; read them "
                                 "before a new counted trial",
    # ----------------------------------------------------------------- live gateway identity (R-1)
    "gateway.not_configured": "the gateway is not configured",
    "gateway.not_connected": "the gateway is not connected ({connection})",
    "gateway.snapshot_stale": "the last gateway snapshot is {age}s old (limit {max_age}s)",
    "gateway.snapshot_undated": "the gateway snapshot has no time",
    "gateway.no_account": "the connected terminal reports no account",
    # ----------------------------------------------------------------- strategy lifecycle (v03.5.0)
    "lifecycle.basis_registered": "registered; no backtest is recorded",
    "lifecycle.basis_failed": "backtest FAIL recorded (trial {rows})",
    "lifecycle.basis_passed": "trial #{row} PASS, listed as PASS in the recorded results of {campaign} (event {event})",
    "lifecycle.basis_backtested": "backtested without a FAIL and without a recorded campaign PASS ({trials})",
    "lifecycle.unknown_action": "unknown lifecycle action {action}",
    "lifecycle.not_allowed": "{action} is not an allowed transition from {state}",
    "lifecycle.no_prior_state": "{action}: no earlier state is recorded",
    "lifecycle.failed_never_promoted": "a failed strategy can never be promoted ({basis})",
    "lifecycle.needs_campaign_pass": "needs a backtest PASS listed in a recorded campaign result",
    "lifecycle.holdout_already_used": "the one-time hold-out evaluation of this version is already used",
    "lifecycle.needs_holdout_validated": "needs a recorded, non-synthetic hold-out evaluation that validated the version",
    "lifecycle.paper_requirement": (
        "forward Qualified PAPER not complete: {weeks} of {min_weeks} weeks active, {trades} of {min_trades} closed trades"
    ),
    "lifecycle.active_assignment": "the version has {count} active runtime assignment(s): unassign it first",
    "lifecycle.reason_required": "a reason of at least 3 characters is required",
    "lifecycle.holdout_only": "only the hold-out evaluation records this transition",
    "lifecycle.holdout_needs_qualified": "the hold-out needs a version in qualification_passed (state {state})",
    "lifecycle.holdout_synthetic_refused": "a synthetic hold-out source is refused here",
    "lifecycle.holdout_not_authorized": "the hold-out evaluation needs the operator's explicit authorization ({env})",
    "lifecycle.holdout_evaluation_error": "the hold-out evaluation failed ({error}); its one-time use is consumed",
    "lifecycle.unknown_version": "unknown strategy version or draft {id}",
    "lifecycle.compare_count": "compare between {min} and {max} versions",
    "lifecycle.clone_invalid": "the cloned specification is not valid: {detail}",
    "lifecycle.clone_is_registered": "the clone has the content of a registered version: give it another version label",
    "lifecycle.clone_label_taken": "{strategy} {version} is already registered or drafted",
    "lifecycle.delete_registered": (
        "a registered version is never deleted (its trials, campaign history and DSR contribution are permanent)"
    ),
    "lifecycle.delete_has_evidence": "the draft has evidence or records and cannot be deleted",
    "lifecycle.delete_has_dependents": "{count} draft(s) were cloned from this draft",
    "lifecycle.bulk_invalid": "a bulk action takes 1 to {max} versions and archive, restore or disable",
    # ----------------------------------------------------------------- strategy promotion (v03.5.1)
    "lifecycle.needs_approval": "{action} is recorded only through an approved operator approval (Approvals)",
    "promotion.not_an_approval_action": "{action} needs no operator approval",
    "promotion.request_open": "an approval request for {action} of this version is already open (#{request})",
    "promotion.unknown_request": "unknown approval request #{request}",
    "promotion.already_decided": "approval request #{request} is already decided ({decision})",
    "promotion.self_approval_forbidden": "the approval policy forbids deciding your own request (self_approval: forbidden)",
    "promotion.evidence_mismatch": "the decision names evidence {given}, the request rests on {requested}",
    "promotion.evidence_changed": (
        "the evidence changed since the request (requested {requested}, now {current}): reject it and request again"
    ),
    "promotion.holdout_needs_approval": (
        "the hold-out evaluation needs an approved operator approval of evaluate_holdout (decision OD-P1)"
    ),
    "promotion.holdout_approval_not_required": (
        "the hold-out evaluation needs no operator approval under the current decisions (OD-P1)"
    ),
    "promotion.holdout_seal_refused": "the export cannot be sealed as the protected hold-out: {detail}",
    "promotion.engine_not_in_build": (
        "the hold-out evaluation engine is not in this build (release line): nothing was claimed or read"
    ),
    "promotion.holdout_dataset_invalid": "the sealed hold-out descriptor is not valid: {detail}",
    "promotion.holdout_dataset_synthetic": "a synthetic hold-out descriptor is refused here",
    "promotion.holdout_dataset_known": "this sealed hold-out dataset is already registered ({dataset})",
    "promotion.holdout_dataset_unknown": "unknown sealed hold-out dataset {dataset}",
    "promotion.holdout_dataset_mismatch": "the sealed hold-out dataset does not fit the version: {detail}",
    "promotion.holdout_load_needs_claim": (
        "the protected hold-out is read only after this version's one-time claim is committed"
    ),
    "promotion.holdout_load_other_dataset": "the committed claim of this version names another dataset",
    "promotion.holdout_load_completed": "the hold-out evaluation of this version is complete: its data are never read again",
    "promotion.holdout_load_file": "the sealed file does not match its descriptor: {detail}",
    "promotion.holdout_inputs_missing": "the recorded inputs of the hold-out evaluation are incomplete: {detail}",
    "promotion.validation_missing": (
        "a strategy found by local evolution needs a recorded passing validation on released independent validation "
        "data before any promotion step: {detail}"
    ),
    "promotion.native_acceptance_missing": (
        "mark_demo_eligible needs native acceptance (imported Windows Strategy Tester evidence of an accepted "
        "executor within the declared tolerances): {acceptance} ({reason})"
    ),
    "promotion.step_qualification_met": "trial #{row} PASS in the recorded results of {campaign}",
    "promotion.step_qualification_missing": "no backtest PASS listed in a recorded campaign result",
    "promotion.step_holdout_unused": (
        "not evaluated: the one-time evaluation is a host command with the operator's authorization"
    ),
    "promotion.step_holdout_claimed": "claimed; the evaluation is running or was interrupted (never repeated)",
    "promotion.step_holdout_validated": "validated (non-synthetic)",
    "promotion.step_holdout_synthetic": "validated by a SYNTHETIC source: never counts for a promotion",
    "promotion.step_holdout_failed": "failed: the version is qualification_failed (final)",
    "promotion.step_holdout_error": "the evaluation failed ({error}); its one-time use is consumed",
    "promotion.step_approval_none": "no approval requested",
    "promotion.step_approval_pending": "request #{request} waits for a decision",
    "promotion.step_approval_approved": "approved (request #{request})",
    "promotion.step_approval_rejected": "request #{request} rejected: a new request is needed",
    "promotion.step_reached": "reached",
    "promotion.step_not_reached": "not reached",
    "promotion.step_paper_progress": (
        "{weeks} of {min_weeks} weeks active, {trades} of {min_trades} closed qualified PAPER trades"
    ),
    "promotion.step_execution_locked": (
        "execution stays locked: DEMO eligibility is a record and never enables an order"
    ),
    # ----------------------------------------------------------------- Strategy Router: qualification
    "router.backtest_pass": "trial #{trial} PASS on {server}",
    "router.backtest_pass_unknown_server": "trial #{trial} PASS on an unknown server",
    "router.backtest_none_pass": "{count} backtest trial(s) recorded, none PASS ({verdicts})",
    "router.backtest_none": "no backtest trial is recorded",
    "router.holdout_unavailable": (
        "not available: a backtest trial never contains the hold-out, and no hold-out evaluation "
        "is recorded (it needs a separate operator approval)"
    ),
    "router.forward_paper_unavailable": (
        "not available: no forward PAPER record of a strategy version exists (the PAPER ledgers "
        "hold AI-signal trades, not router assignments)"
    ),
    # ----------------------------------------------------------------- Strategy Router: compatibility
    "router.engine_mt5": "engine {engine}",
    "router.engine_other": "a {engine} strategy cannot run on the MT5 gateway",
    "router.account_mismatch": (
        "the terminal is logged into {terminal_server}, the active account record says "
        "{record_server}"
    ),
    "router.account_none": "no active DEMO account and no terminal account is known",
    "router.account_unconfirmed": (
        "{reason}: the active account record says {server}, not confirmed by the terminal"
    ),
    "router.account_not_demo": "the gateway account is {kind}, not DEMO",
    "router.account_demo": "DEMO on {server}",
    "router.evidence_complete": "evidence complete on {server}",
    "router.evidence_none": "no broker server has complete evidence for this version",
    "router.evidence_none_rows": (
        "no broker server has complete evidence for this version (evidence rows on {servers})"
    ),
    "router.evidence_incompatible": (
        "INCOMPATIBLE: the evidence is from {ready}; the gateway account is on {server}. Evidence "
        "of one broker server is never counted for another (IC-2a)"
    ),
    "router.evidence_server_unknown": (
        "the evidence is from {ready}; the gateway account's server is not known yet, so it is "
        "compared once the server is known (IC-2a)"
    ),
    "router.backtest_server_none": "no PASS backtest trial on {server}",
    "router.backtest_server_unknown": (
        "PASS backtest trial(s) on {servers}; the gateway account's server is not known yet"
    ),
    "router.no_pass_trial": "no PASS backtest trial is recorded",
    "router.symbol_not_served": "{instrument} is not among the gateway's instruments",
    "router.symbol_unresolved": "{instrument} is monitored; its broker symbol is not resolved yet",
    "router.symbol_unconfirmed": (
        "{instrument} is monitored; {reason}, so its broker symbol is not confirmed"
    ),
    "router.contract_unknown": (
        "compared only while the gateway is connected to the evidence server and the export "
        "recorded the symbol specification"
    ),
    # ----------------------------------------------------------------- System Health
    "health.backend_uptime": "maq-api, uptime {seconds}s",
    "health.config_valid": "{directory}/ is valid",
    "health.execution_disabled": "DISABLED: broker writes are locked in code (Phase 1)",
    # ----------------------------------------------------------------- AI provider configuration
    "agents.cli_disabled": "disabled in config/model_config.yaml",
    "agents.cli_found": "CLI `{command}` found on PATH",
    "agents.cli_missing": "CLI `{command}` not found on PATH",
    "agents.api_disabled": "disabled in config/deepseek_config.yaml",
    "agents.api_key_set": "API key variable {variable} is set",
    "agents.api_key_missing": "API key variable {variable} is not set",
    "agents.ui_account": "API account '{name}' ({state}, {key}; Settings → AI Providers)",
    "agents.account_enabled": "enabled",
    "agents.account_disabled": "disabled",
    "agents.key_stored": "key stored",
    "agents.no_key": "no key",
    "agents.account_missing": "no account yet: add an API key in Settings → AI Providers",
    # ----------------------------------------------------------------- operator actions inbox (F4, wave 4)
    "operator_actions.notice": (
        "Read only: this list never performs an action. Each action is taken on its own page, with a fresh "
        "re-authentication where that page requires one."
    ),
    "operator_actions.campaign_start": "Start the draft campaign {campaign}",
    "operator_actions.campaign_resume": "Resume the paused campaign {campaign}",
    "operator_actions.campaign_recovery": "{campaign}: the automatic recovery attempts are used up; decide on a further recovery",
    "operator_actions.campaign_dataset": "{campaign}: robustness waits for a compatible registered development dataset",
    "operator_actions.campaign_continuation": "{campaign}: Continue Research needs a new model and AI budget",
    "operator_actions.campaign_gate": "{campaign}: the step {step} waits for the operator gate {gate_name}",
    "operator_actions.campaign_review": "{campaign}: the evaluation is incomplete; review the technically failed jobs",
    "operator_actions.approval_pending": "Decide approval request #{request}: {action} of {strategy} {version}",
    "operator_actions.paper_not_enrolled": "{strategy} {version} is eligible for qualified PAPER but no EA portfolio runs it",
    "operator_actions.exploratory_not_enrolled": "Version {version} of campaign {campaign} is eligible for exploratory PAPER but not enrolled",
    "operator_actions.native_evidence": "{strategy} {version} waits for accepted native evidence (Windows Strategy Tester run and import)",
    "operator_actions.ea_emergency_stopped": "EA portfolio {portfolio} is EMERGENCY STOPPED",
    "operator_actions.ea_heartbeat_stale": "EA portfolio {portfolio} is {state} but its EA heartbeat is {health}",
    "operator_actions.blocked_promotion_disabled": "promotion is disabled on this server (MAQ_API_ENABLE_PROMOTION)",
    "operator_actions.blocked_exploratory_unreleased": "exploratory PAPER is not released (EXPLORATORY_PAPER_RELEASED)",
    # ----------------------------------------------------------------- legacy factory campaign routes (F6a)
    "factory.legacy_route_deprecated": (
        "legacy route {route}: create and run research campaigns in Strategy Research (/research/campaigns)"
    ),
    # ----------------------------------------------------------------- unified PAPER / DEMO ledger (F10)
    "ledger.notice": (
        "Totals are per mode only: simulated PAPER results and broker-executed DEMO results are never added together."
    ),
    "ledger.excluded_legacy_paper": "legacy PAPER mirror ({tables}): excluded until decision D8",
    "ledger.excluded_crypto_paper": "crypto PAPER ledger {engine}: excluded until decision D8",
    "ledger.excluded_ea_demo": "EA DEMO portfolio trades: broker-executed results are read from execution_deals only",
    "ledger.excluded_lab_deals": "lab terminal deals: neither a PAPER nor a DEMO result",
    "ledger.invalid_cursor": "the cursor is not valid for this ledger",
}

#: code -> English template (``str.format`` placeholders). Read-only.
TEMPLATES: Final[Mapping[str, str]] = MappingProxyType(_TEMPLATES)


def placeholders(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


def ref(code: str, **params: Param) -> MessageRef:
    """A coded message; refuses an unknown code or a parameter set that differs from the
    template's placeholders (so the text and the code can never disagree)."""
    template = TEMPLATES[code]
    if set(params) != placeholders(template):
        raise ValueError(f"{code}: parameters {sorted(params)} do not match its template")
    return {"code": code, "params": dict(params)}


def render(message: MessageRef) -> str:
    """The English text of a coded message (nested messages rendered in place)."""
    values = {k: render(v) if isinstance(v, dict) else v for k, v in message["params"].items()}
    return TEMPLATES[message["code"]].format(**values)


def coded(code: str, **params: Param) -> tuple[str, MessageRef]:
    """``(English text, message)`` of one code."""
    message = ref(code, **params)
    return render(message), message
