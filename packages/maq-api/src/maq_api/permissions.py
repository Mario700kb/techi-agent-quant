"""Route permission classification (ADR-0015 §1, §7; D-03, D-24).

Every API route is either in ``PUBLIC_ROUTES`` (the complete, exact public list) or has one
permission in ``ROUTE_PERMISSIONS``. A route test fails on any unclassified route. In Phase 3
every permission maps to the single ``admin`` role (D-03); the classification exists so that
later roles and the admin-network rule (D-44) attach to routes, not to handlers.
"""

from __future__ import annotations

from enum import StrEnum

API = "/api/v1"


class Permission(StrEnum):
    READ = "read"
    OPERATE = "operate"
    CONFIGURE = "configure"
    MANAGE_CREDENTIALS = "manage_credentials"
    MANAGE_OPERATORS = "manage_operators"
    # v03.23.0 (AI Fusion 2.0): separate from CONFIGURE so a later role can hold one without the others
    START_EXPERIMENT = "start_experiment"
    ACTIVATE_POLICY = "activate_policy"
    EMERGENCY_STOP = "emergency_stop"


# Reachable without a session. Nothing else is (B1/B2).
PUBLIC_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", f"{API}/livez"),
        ("GET", f"{API}/auth/status"),
        ("POST", f"{API}/auth/login"),
        ("POST", f"{API}/auth/totp"),
        # OD-36 A (ADR-0015 amendment "Passkeys"): passkey sign-in, rate-limited like /auth/login
        ("POST", f"{API}/auth/passkey/options"),
        ("POST", f"{API}/auth/passkey/verify"),
    }
)

# Reachable with a password-verified, enrolment-only session (operator without TOTP yet).
ENROLMENT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", f"{API}/auth/session"),
        ("POST", f"{API}/auth/totp/enrol"),
        ("POST", f"{API}/auth/totp/enrol/confirm"),
        ("POST", f"{API}/auth/logout"),
    }
)

_R, _O, _C, _M = (
    Permission.READ,
    Permission.OPERATE,
    Permission.CONFIGURE,
    Permission.MANAGE_OPERATORS,
)
_K = Permission.MANAGE_CREDENTIALS
ROUTE_PERMISSIONS: dict[tuple[str, str], Permission] = {
    # system
    ("GET", f"{API}/overview"): _R,
    ("GET", f"{API}/health"): _R,
    ("GET", f"{API}/backup-status"): _R,
    # A4 research evidence (read-only)
    ("GET", f"{API}/research/evidence"): _R,
    ("GET", f"{API}/research/evidence/{{evidence_id}}"): _R,
    ("GET", f"{API}/research/evidence/{{evidence_id}}/trades"): _R,
    ("GET", f"{API}/research/legacy"): _R,
    ("GET", f"{API}/research/results"): _R,
    # A5 research learning (diagnostics on read; hypotheses as immutable versions)
    ("GET", f"{API}/research/evidence/{{evidence_id}}/diagnostics"): _R,
    ("GET", f"{API}/research/learning"): _R,
    ("GET", f"{API}/research/knowledge"): _R,
    ("GET", f"{API}/research/hypotheses/{{key}}"): _R,
    ("POST", f"{API}/research/hypotheses"): _C,
    ("POST", f"{API}/research/hypotheses/{{key}}/status"): _C,
    ("GET", f"{API}/research/strategies/{{strategy_version}}"): _R,
    ("GET", f"{API}/research/spans"): _R,
    ("GET", f"{API}/research/agents"): _R,
    ("POST", f"{API}/research/experiments"): _C,
    ("POST", f"{API}/research/experiments/{{key}}/trials"): _C,
    ("POST", f"{API}/research/validations"): _C,
    ("POST", f"{API}/research/agents/estimate"): _C,
    ("POST", f"{API}/research/agents/run"): _C,
    # A6 historical data infrastructure
    ("GET", f"{API}/research/datasets"): _R,
    ("GET", f"{API}/research/acquisition"): _R,
    ("GET", f"{API}/research/datasets/{{key}}"): _R,
    ("GET", f"{API}/research/cost-profiles"): _R,
    ("GET", f"{API}/research/protocols"): _R,
    ("POST", f"{API}/research/cost-profiles"): _C,
    ("POST", f"{API}/research/protocols"): _C,
    # AD-05 / AD-06 market factor studies (FS-1)
    ("GET", f"{API}/research/factor-studies"): _R,
    ("GET", f"{API}/research/factor-studies/{{key}}"): _R,
    ("POST", f"{API}/research/factor-studies"): _C,
    ("POST", f"{API}/research/factor-studies/{{key}}/actions"): _O,
    ("GET", f"{API}/research/confirmatory"): _R,
    ("GET", f"{API}/research/econ-calendar"): _R,
    ("POST", f"{API}/research/confirmatory"): _C,
    ("POST", f"{API}/research/confirmatory/{{key}}/actions"): _O,
    ("POST", f"{API}/research/confirmatory/activation"): _O,
    ("GET", f"{API}/research/confirmatory/frozen"): _R,
    ("GET", f"{API}/research/confirmatory/{{key}}/look-preflight"): _R,
    ("GET", f"{API}/research/confirmatory/{{key}}/report"): _R,
    ("GET", f"{API}/research/confirmatory/{{key}}/result-summary"): _R,
    ("GET", f"{API}/monitor"): _R,
    ("GET", f"{API}/monitor/active"): _R,
    ("GET", f"{API}/research/program-summary"): _R,
    ("GET", f"{API}/research/data-governance"): _R,
    ("POST", f"{API}/research/confirmatory/{{key}}/look"): _O,
    # UI-4 research dashboard (A3 + A4)
    ("GET", f"{API}/terminals"): _R,  # multi-terminal view (read only)
    ("GET", f"{API}/terminals/{{terminal_id}}"): _R,
    ("POST", f"{API}/terminals/{{terminal_id}}/account"): _K,
    ("POST", f"{API}/terminals/{{terminal_id}}/connect"): _K,
    ("POST", f"{API}/terminals/{{terminal_id}}/disconnect"): _K,
    ("POST", f"{API}/terminals/{{terminal_id}}/restart"): _K,
    ("POST", f"{API}/terminals/{{terminal_id}}/bootstrap"): _K,
    ("GET", f"{API}/research/overview"): _R,
    ("GET", f"{API}/research/inputs"): _R,
    # P1 (2026-12-21): the preregistered scalping study (read only; per-run records, never a decision)
    ("GET", f"{API}/research/scalp-study"): _R,
    ("GET", f"{API}/research/jobs"): _R,
    ("GET", f"{API}/research/jobs/{{job_id}}"): _R,
    ("GET", f"{API}/research/evidence/{{evidence_id}}/equity"): _R,
    ("GET", f"{API}/research/compare"): _R,
    ("GET", f"{API}/research/packages"): _R,
    ("POST", f"{API}/research/jobs"): _O,
    ("GET", f"{API}/research/campaigns"): _R,
    # P1-07: the creation form's static configuration
    ("GET", f"{API}/research/campaigns/config"): _R,
    ("GET", f"{API}/research/styles"): _R,  # v03.10.2 (C)
    ("GET", f"{API}/research/campaigns/{{key}}"): _R,
    ("GET", f"{API}/research/campaigns/{{key}}/continuation-parents"): _R,  # WS-A D-3 (read only)
    ("GET", f"{API}/research/campaigns/{{key}}/population"): _R,  # SF2: the evolution population (read only)
    ("GET", f"{API}/research/exploratory-paper"): _R,
    ("POST", f"{API}/research/campaigns"): _C,
    # P2-02: a POST without side effects (always rolled back; no reauth): the creator's permission, never more
    ("POST", f"{API}/research/campaigns/validate"): _C,
    ("POST", f"{API}/research/campaigns/{{key}}/actions"): _O,
    ("POST", f"{API}/research/campaigns/{{key}}/recovery"): _C,
    ("POST", f"{API}/research/campaigns/{{key}}/robustness"): _C,  # H9
    ("POST", f"{API}/research/campaigns/{{key}}/continuation"): _C,
    ("POST", f"{API}/research/evidence/import"): _C,
    ("POST", f"{API}/research/packages"): _C,
    ("POST", f"{API}/research/packages/{{package_id}}/seal"): _C,
    ("GET", f"{API}/host-health"): _R,
    ("GET", f"{API}/system/db-pool"): _R,
    ("GET", f"{API}/events"): _R,
    ("GET", f"{API}/events/engine"): _R,
    ("POST", f"{API}/ingest"): _O,
    ("GET", f"{API}/version"): _R,
    ("GET", f"{API}/control-state"): _R,
    ("GET", f"{API}/runtime"): _R,
    ("GET", f"{API}/stream"): _R,
    # analysis (read)
    ("GET", f"{API}/agents"): _R,
    ("GET", f"{API}/agents/{{agent_id}}"): _R,
    ("GET", f"{API}/agent-outputs/{{output_id}}"): _R,
    ("GET", f"{API}/analysis-runs"): _R,
    ("GET", f"{API}/analysis-runs/{{run_id}}"): _R,
    ("GET", f"{API}/fusion-decisions"): _R,
    ("GET", f"{API}/signals"): _R,
    ("GET", f"{API}/signals/{{signal_id}}"): _R,
    ("GET", f"{API}/timeframes/analysed"): _R,
    ("GET", f"{API}/instruments/analysed"): _R,
    # trading (read-only views; no order route exists)
    ("GET", f"{API}/broker"): _R,
    ("GET", f"{API}/market"): _R,
    ("GET", f"{API}/market/specs"): _R,
    ("GET", f"{API}/market/specs/{{instrument}}/diagnostics"): _R,
    ("POST", f"{API}/gateway/diagnostics"): _O,
    ("GET", f"{API}/market/{{instrument}}/history"): _R,
    ("GET", f"{API}/market/{{instrument}}/bars"): _R,
    ("GET", f"{API}/market/ticks"): _R,
    ("GET", f"{API}/charts/{{portfolio}}"): _R,
    # Phase 3.4: Binance Spot public market data (read-only)
    ("GET", f"{API}/crypto/instruments"): _R,
    ("GET", f"{API}/crypto/{{symbol}}/bars"): _R,
    ("GET", f"{API}/crypto/ticks"): _R,
    ("GET", f"{API}/crypto/health"): _R,
    ("GET", f"{API}/crypto/strategy"): _R,  # crypto plan phase 2
    ("GET", f"{API}/trading/positions"): _R,
    ("GET", f"{API}/trading/deals"): _R,
    ("GET", f"{API}/paper"): _R,
    ("GET", f"{API}/paper/signals"): _R,
    ("GET", f"{API}/paper-demo/ledger"): _R,  # F10 unified PAPER / DEMO read model (read only)
    ("GET", f"{API}/risk"): _R,
    # operator actions
    ("GET", f"{API}/operator/actions"): _R,  # F4 inbox: read only, never performs an action
    ("POST", f"{API}/agents/probe"): _O,
    ("GET", f"{API}/analysis/config"): _R,
    ("GET", f"{API}/analysis/requests"): _R,
    ("GET", f"{API}/analysis/requests/{{request_id}}"): _R,
    ("POST", f"{API}/analysis/requests"): _O,
    ("POST", f"{API}/analysis/requests/{{request_id}}/confirm"): _O,
    ("POST", f"{API}/analysis/requests/{{request_id}}/discard"): _O,
    ("PUT", f"{API}/settings/analysis"): _C,
    ("GET", f"{API}/ai-costs"): _R,
    ("GET", f"{API}/ai-diagnostics"): _R,
    ("GET", f"{API}/ai-diagnostics/evidence"): _R,
    ("GET", f"{API}/ai-diagnostics/experiments"): _R,
    ("GET", f"{API}/ai-diagnostics/decision-statistics"): _R,
    ("GET", f"{API}/ai-diagnostics/scorecard"): _R,
    ("GET", f"{API}/market-context"): _R,
    ("GET", f"{API}/ai-diagnostics/replay"): _R,
    ("GET", f"{API}/ai-diagnostics/cost-optimization"): _R,
    ("GET", f"{API}/ai-usage"): _R,
    ("GET", f"{API}/ai-diagnostics/snapshots"): _R,
    ("GET", f"{API}/ai-diagnostics/learning-evidence"): _R,
    ("PUT", f"{API}/settings/ai-budget"): _C,
    # Strategy Factory SF-1 (research only: no backtest, no PAPER, no order)
    ("GET", f"{API}/factory/strategies"): _R,
    ("GET", f"{API}/factory/research"): _R,
    ("GET", f"{API}/factory/versions/{{version_id}}"): _R,
    ("POST", f"{API}/factory/versions"): _C,
    ("GET", f"{API}/factory/cost-profile"): _R,
    ("GET", f"{API}/factory/cost-profiles"): _R,
    ("POST", f"{API}/factory/cost-profiles"): _C,
    ("POST", f"{API}/factory/campaigns"): _C,
    ("POST", f"{API}/factory/campaigns/{{name}}/register"): _C,
    ("POST", f"{API}/factory/campaigns/{{name}}/freeze"): _C,
    ("GET", f"{API}/factory/lab"): _R,
    ("GET", f"{API}/factory/cost-models"): _R,
    ("POST", f"{API}/factory/lab/preview"): _C,
    ("POST", f"{API}/factory/lab/campaigns"): _C,
    # v03.5.0 Strategy Manager + lifecycle (records only; every write needs reauth)
    ("GET", f"{API}/factory/manager"): _R,
    ("GET", f"{API}/factory/manager/compare"): _R,
    ("GET", f"{API}/factory/manager/versions/{{version_id}}"): _R,
    ("GET", f"{API}/factory/lifecycle/{{version_id}}"): _R,
    ("POST", f"{API}/factory/lifecycle/{{version_id}}"): _C,
    ("POST", f"{API}/factory/manager/bulk"): _C,
    ("POST", f"{API}/factory/drafts"): _C,
    ("GET", f"{API}/factory/drafts/{{draft_id}}"): _R,
    ("GET", f"{API}/factory/deletion/{{target_id}}"): _R,
    ("POST", f"{API}/factory/drafts/{{target_id}}/delete"): _C,
    # v03.5.1 strategy promotion: the gating chain, approvals (request / decision), sealed hold-out descriptors
    ("GET", f"{API}/factory/promotion/{{version_id}}"): _R,
    ("GET", f"{API}/factory/approvals"): _R,
    ("GET", f"{API}/factory/holdout-datasets"): _R,
    ("POST", f"{API}/factory/approvals"): _C,
    ("POST", f"{API}/factory/approvals/{{request_id}}/decision"): _C,
    ("PUT", f"{API}/settings/ai-prices"): _C,
    # Strategy Router P4 (single MT5 gateway; records only, never executes; write needs reauth)
    ("GET", f"{API}/router"): _R,
    ("POST", f"{API}/router/assignments"): _C,
    # Trading Control Center (v03.5.0): TECHI EA PAPER portfolios; no broker order. Configuration
    # writes and start/resume need reauth; pause/stop/emergency_stop need a session and CSRF only.
    ("GET", f"{API}/ea"): _R,
    ("GET", f"{API}/ea/portfolios/{{portfolio_id}}"): _R,
    ("GET", f"{API}/ea/portfolios/{{portfolio_id}}/ledger"): _R,
    ("GET", f"{API}/ea/portfolios/{{portfolio_id}}/equity"): _R,
    ("POST", f"{API}/ea/portfolios"): _C,
    ("POST", f"{API}/ea/portfolios/{{portfolio_id}}/archive"): _C,
    ("POST", f"{API}/ea/portfolios/{{portfolio_id}}/assignments"): _C,
    ("POST", f"{API}/ea/portfolios/{{portfolio_id}}/assignments/withdraw"): _C,
    ("POST", f"{API}/ea/portfolios/{{portfolio_id}}/control"): _O,
    ("POST", f"{API}/ea/portfolios/{{portfolio_id}}/restore-prev-state"): _C,
    ("GET", f"{API}/scheduler"): _R,
    ("GET", f"{API}/scheduler/hold-analytics"): _R,
    ("PUT", f"{API}/scheduler/settings"): _C,
    # v03.23.0 AI Fusion 2.0: view / activate a capability / start an experiment / stop are separate permissions
    ("GET", f"{API}/fusion2/overview"): _R,
    ("GET", f"{API}/fusion2/agents"): _R,
    ("GET", f"{API}/fusion2/protocols"): _R,
    ("PUT", f"{API}/fusion2/flags"): Permission.ACTIVATE_POLICY,
    ("POST", f"{API}/fusion2/experiments/{{key}}/start"): Permission.START_EXPERIMENT,
    ("POST", f"{API}/fusion2/experiments/{{key}}/stop"): Permission.EMERGENCY_STOP,
    ("POST", f"{API}/fusion2/emergency-stop"): Permission.EMERGENCY_STOP,
    ("GET", f"{API}/fusion2/activation"): _R,
    ("POST", f"{API}/fusion2/experiments/{{key}}/pause"): Permission.EMERGENCY_STOP,
    ("POST", f"{API}/fusion2/experiments/{{key}}/resume"): Permission.START_EXPERIMENT,
    ("POST", f"{API}/fusion2/activation/start"): Permission.ACTIVATE_POLICY,
    ("POST", f"{API}/fusion2/activation/pause"): Permission.EMERGENCY_STOP,
    ("POST", f"{API}/fusion2/activation/resume"): Permission.ACTIVATE_POLICY,
    # v03.26.0 Scalping Experimental PAPER (virtual account, no broker route)
    ("GET", f"{API}/scalping"): _R,
    ("PUT", f"{API}/scalping/config"): Permission.ACTIVATE_POLICY,
    ("POST", f"{API}/scalping/activate"): Permission.START_EXPERIMENT,
    ("POST", f"{API}/scalping/stop"): Permission.EMERGENCY_STOP,
    ("POST", f"{API}/scalping/emergency-stop"): Permission.EMERGENCY_STOP,
    # the global AI assistant: it reads and prepares; an approval always needs a new password and code
    ("GET", f"{API}/assistant/state"): _R,
    ("GET", f"{API}/assistant/settings"): _R,
    ("PUT", f"{API}/assistant/settings"): _C,
    ("POST", f"{API}/assistant/connection/test"): _O,
    ("GET", f"{API}/assistant/tools"): _R,
    ("GET", f"{API}/assistant/audit"): _R,
    ("GET", f"{API}/assistant/conversations"): _R,
    ("POST", f"{API}/assistant/conversations"): _O,
    ("GET", f"{API}/assistant/conversations/{{conversation_id}}"): _R,
    ("POST", f"{API}/assistant/conversations/{{conversation_id}}/delete"): _O,
    ("POST", f"{API}/assistant/conversations/{{conversation_id}}/messages"): _O,
    ("GET", f"{API}/assistant/turns/{{turn_id}}/events"): _R,
    ("POST", f"{API}/assistant/turns/{{turn_id}}/stop"): _O,
    ("GET", f"{API}/assistant/tasks"): _R,
    ("POST", f"{API}/assistant/tasks/{{task_id}}/approve"): _C,
    ("POST", f"{API}/assistant/tasks/{{task_id}}/reject"): _O,
    ("POST", f"{API}/assistant/tasks/{{task_id}}/withdraw"): _O,
    ("GET", f"{API}/assistant/tasks/{{task_id}}"): _R,
    ("POST", f"{API}/assistant/tasks/{{task_id}}/confirm"): _O,
    ("POST", f"{API}/assistant/tasks/{{task_id}}/archive"): _O,
    ("POST", f"{API}/assistant/tasks/{{task_id}}/outcome"): _O,
    # settings
    ("GET", f"{API}/settings"): _R,
    ("PUT", f"{API}/settings/preferences"): _C,
    # operator account (M5)
    ("POST", f"{API}/auth/logout-all"): _O,
    ("GET", f"{API}/auth/sessions"): _R,
    ("POST", f"{API}/auth/recovery-codes"): _M,
    # OD-36 A: passkeys of the signed-in operator (register / revoke need a fresh password + TOTP)
    ("GET", f"{API}/auth/passkeys"): _R,
    ("GET", f"{API}/ai-diagnostics/malformed"): _R,
    ("POST", f"{API}/auth/passkeys/register/options"): _M,
    ("POST", f"{API}/auth/passkeys/register"): _M,
    ("PUT", f"{API}/auth/passkeys/{{passkey_id}}"): _M,
    ("POST", f"{API}/auth/passkeys/{{passkey_id}}/revoke"): _M,
    # Settings → AI Providers (ADR-0018): every write also needs password + TOTP (reauth)
    ("GET", f"{API}/config/ai-providers"): _R,
    ("PUT", f"{API}/config/paid-analysis"): _K,
    ("GET", f"{API}/config/analysis-schedule"): _R,
    ("PUT", f"{API}/config/analysis-schedule"): _K,
    ("PUT", f"{API}/config/crypto-halt"): _K,
    ("PUT", f"{API}/config/intraday-halt"): _K,
    # Settings → MT5 accounts (ADR-0018 §5)
    ("GET", f"{API}/config/mt5-accounts"): _R,
    ("POST", f"{API}/config/mt5-accounts"): _K,
    ("PUT", f"{API}/config/mt5-accounts/{{account_id}}"): _K,
    ("PUT", f"{API}/config/mt5-accounts/{{account_id}}/password"): _K,
    ("POST", f"{API}/config/mt5-accounts/{{account_id}}/activate"): _K,
    ("POST", f"{API}/config/mt5-accounts/{{account_id}}/deactivate"): _K,
    ("POST", f"{API}/config/mt5-accounts/{{account_id}}/delete"): _K,
    ("POST", f"{API}/config/mt5-accounts/{{account_id}}/connect"): _K,
    ("GET", f"{API}/config/ai-accounts"): _R,
    ("GET", f"{API}/config/ai-accounts/{{account_id}}"): _R,
    ("POST", f"{API}/config/ai-accounts"): _K,
    ("PUT", f"{API}/config/ai-accounts/{{account_id}}"): _K,
    ("PUT", f"{API}/config/ai-accounts/{{account_id}}/key"): _K,
    ("POST", f"{API}/config/ai-accounts/{{account_id}}/test"): _K,
    ("POST", f"{API}/config/ai-accounts/{{account_id}}/key/delete"): _K,
    ("POST", f"{API}/config/ai-accounts/{{account_id}}/delete"): _K,
    # v03.5.0 AI Models / AI Profiles / Configuration history (every write: reauth, a new version)
    ("GET", f"{API}/config/ai-models"): _R,
    ("GET", f"{API}/config/ai-models/research-options"): _R,
    ("GET", f"{API}/config/ai-models/{{key}}/research-entry"): _R,
    ("POST", f"{API}/config/ai-models"): _K,
    ("PUT", f"{API}/config/ai-models/{{key}}"): _K,
    ("POST", f"{API}/config/ai-models/{{key}}/test"): _K,
    ("GET", f"{API}/config/ai-profiles"): _R,
    ("POST", f"{API}/config/ai-profiles/{{key}}"): _K,
    ("POST", f"{API}/config/ai-profiles/{{key}}/activate"): _K,
    ("POST", f"{API}/config/ai-prompts/{{key}}"): _K,
    ("GET", f"{API}/config/versions"): _R,
    ("GET", f"{API}/config/versions/{{kind}}/{{key}}"): _R,
    ("GET", f"{API}/config/versions/{{kind}}/{{key}}/diff"): _R,
    ("GET", f"{API}/config/versions/{{kind}}/{{key}}/{{version}}"): _R,
    ("POST", f"{API}/config/versions/{{kind}}/{{key}}/{{version}}/activate"): _K,
    ("POST", f"{API}/config/versions/{{kind}}/{{key}}/{{version}}/discard"): _K,
    ("POST", f"{API}/config/versions/{{kind}}/{{key}}/rollback"): _K,
    # docs (only mounted with MAQ_API_ENABLE_DOCS=1, loopback only)
    ("GET", f"{API}/docs"): _R,
    ("GET", f"{API}/openapi.json"): _R,
}


def permission_for(method: str, path: str) -> Permission | None:
    """The permission a route needs, or None when it is public/enrolment or unknown."""
    if method == "HEAD":
        method = "GET"
    return ROUTE_PERMISSIONS.get((method, path))
