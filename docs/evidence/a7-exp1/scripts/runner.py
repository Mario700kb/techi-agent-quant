"""A7 EXP1 runner: executed INSIDE the api container (keys never leave the host).

Reads /tmp/a7-input.json. Per scenario it asks the four live V1 agents (live accounts, live profile
prompts, live schema validation: exactly what the scheduler would call) and the four V2 roles (same
accounts and transport, the V2 prompts and schemas from the input), all on the SAME snapshot.
Writes nothing to the database. Budget guard: at most MAX_CALLS calls and never a round whose p90
cost would take the spend above CAP_USD. Output: /tmp/a7-output.json.
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

MAX_CALLS = 160
CAP_USD = 4.04
P90 = {"claude": 0.03028, "deepseek": 0.00863, "gemini": 0.04070, "gpt": 0.00128}
IDS = ["claude", "gemini", "gpt", "deepseek"]

from maq_api.context import AppContext  # noqa: E402
from maq_api.services import ai_costs, api_agents  # noqa: E402
from maq_api.services import providers as ai_providers  # noqa: E402
from maq_api.services.analysis import build_provider_agents, legacy  # noqa: E402
from maq_api.settings import ApiSettings  # noqa: E402

data = json.load(open("/tmp/a7-input.json"))
ctx = AppContext.create(ApiSettings.from_env())
svc = ctx.analysis
root = svc.project_root
accounts = svc.resolve_accounts(IDS)
missing = [a for a in IDS if a not in accounts]
if missing:
    sys.exit(f"no enabled account for {missing}")
config = svc._config()
v1_agents = {a.name: a for a in build_provider_agents(
    config, IDS, root, timeouts=svc.provider_timeouts(), accounts=accounts,
    system_prompts=svc.live_profile().system_prompts())}
v1_prompt_versions = {k: __import__("hashlib").sha256(v.encode()).hexdigest()
                      for k, v in (svc.live_profile().system_prompts() or {}).items()}
build_prompt = legacy("agents.prompt_builder", root).build_prompt
extract = legacy("agents.json_utils", root).extract_json_object
api, defaults = config.deepseek.api, config.deepseek.request_defaults
deepseek = api_agents.DeepSeekParams(api.base_url, defaults.temperature, defaults.top_p,
                                     defaults.max_tokens, bool(defaults.thinking))
v2_agents = {}
for role, spec in data["v2"].items():
    model_agent = data["role_models"][role]
    account = accounts[model_agent]
    schema = spec["schema"]
    v2_agents[role] = (model_agent, api_agents.ApiSignalAgent(
        name=model_agent, account=account,
        provider_label=f"{ai_providers.PROVIDERS[model_agent].label} API",
        complete=api_agents.completion_for(account, deepseek), system_prompt=spec["system_prompt"],
        prompt_for=lambda snap, schema=schema: build_prompt(snap, schema),
        parse=lambda text: extract(text)))

with ctx.database.session() as session:
    prices = ai_costs.prices(session)


def cost(agent, provider_id):
    usage = agent.last_usage or {}
    price = prices.get(agent.model)
    if price is not None and usage:
        return round(price.cost(usage.get("prompt_tokens"), usage.get("completion_tokens")), 6), "price"
    return P90[provider_id], "p90_fallback"


def call(kind, key, provider_id, agent, snapshot):
    started = time.monotonic()
    out = {"kind": kind, "key": key, "provider": provider_id}
    try:
        out["signal"] = agent.generate_signal(snapshot)
        out["status"] = "ok"
    except Exception as error:  # an invalid or failed answer counts as live would: no signal
        out["status"], out["error"] = "error", f"{type(error).__name__}: {str(error)[:300]}"
    out["latency_s"] = round(time.monotonic() - started, 2)
    out["model"] = agent.model
    out["usage"] = agent.last_usage
    out["cost_usd"], out["cost_basis"] = cost(agent, provider_id)
    return out


results, spent, calls, stopped = [], 0.0, 0, None
with ThreadPoolExecutor(max_workers=8) as pool:
    for scenario in data["scenarios"]:
        jobs = [("v1", a, a, v1_agents[a]) for a in IDS] + [
            ("v2", role, model, agent) for role, (model, agent) in v2_agents.items()]
        round_p90 = sum(P90[p] for _, _, p, _ in jobs)
        if calls + len(jobs) > MAX_CALLS or spent + round_p90 > CAP_USD:
            stopped = f"budget guard before {scenario['id']}: calls {calls}, spent {spent:.4f}"
            break
        futures = [pool.submit(call, k, key, p, ag, scenario["snapshot"]) for k, key, p, ag in jobs]
        answers = [f.result() for f in futures]
        calls += len(answers)
        spent += sum(a["cost_usd"] for a in answers)
        results.append({"id": scenario["id"], "snapshot_sha256": scenario["snapshot_sha256"],
                        "answers": answers})
        print(f"{scenario['id']} calls={calls} spent={spent:.4f}", file=sys.stderr, flush=True)
        json.dump({"partial": True, "calls": calls, "spent_usd": round(spent, 6), "results": results},
                  open("/tmp/a7-output.json", "w"))

json.dump({"calls": calls, "spent_usd": round(spent, 6), "stopped": stopped,
           "v1_prompt_versions": v1_prompt_versions,
           "v1_models": {a: v1_agents[a].model for a in IDS},
           "results": results}, open("/tmp/a7-output.json", "w"))
print(json.dumps({"calls": calls, "spent_usd": round(spent, 4), "stopped": stopped}))
