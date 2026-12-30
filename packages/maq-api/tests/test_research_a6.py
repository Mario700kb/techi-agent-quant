"""A6 historical data infrastructure: dataset manifests, classification proposals, the cost register and v2 protocol
drafts (SYNTHETIC exports only; the protected hold-out is never opened)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.cli import main as cli
from maq_api.research import datasets, prereg
from maq_api.services import research_costs as costs
from tests.auth_support import PASSWORD, fresh_code

from .test_factory_evidence import export_bytes

API = "/api/v1/research"


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def with_header(data: bytes) -> bytes:
    """The synthetic export with a complete header (first_bar / last_bar / requested range from its own rows)."""
    lines = data.split(b"\n")
    rows = [
        ln for ln in lines[1:] if ln and not ln.startswith(b"#") and not ln.startswith(b"time,")
    ]
    first, last = rows[0].split(b",")[0], rows[-1].split(b",")[0]
    out = []
    for ln in lines:
        if ln.startswith(b"# requested_from="):
            ln = b"# requested_from=" + first
        elif ln.startswith(b"# requested_to="):
            ln = b"# requested_to=" + last
            out += [ln, b"# first_bar=" + first, b"# last_bar=" + last]
            continue
        out.append(ln)
    return b"\n".join(out)


def export_at(end: datetime, n: int = 600) -> bytes:
    data, _ = export_bytes(n=n, end_utc=end)
    return with_header(data)


def export_2019() -> bytes:
    return export_at(datetime(2019, 6, 14, 20, 0, tzinfo=UTC))


# ---------------------------------------------------------------------------- manifests
def test_the_holdout_is_refused_from_the_header_before_any_row_is_read() -> None:
    late = export_at(datetime(2026, 9, 1, 10, 0, tzinfo=UTC), n=50)
    head = b"".join(line + b"\n" for line in late.split(b"\n") if line.startswith(b"#"))
    with pytest.raises(datasets.DatasetRefused) as refused:
        datasets.build(head + b"THIS ROW IS NEVER PARSED\n", source="t", provenance="t")
    assert refused.value.code == "holdout_refused"
    with pytest.raises(datasets.DatasetRefused) as named:
        datasets.guard_filename("XAUUSD_ticks_ICMarketsSC-Demo_20261123.csv")
    assert named.value.code == "holdout_refused"
    datasets.guard_filename("XAUUSD_M1_2019.csv")  # a historical name passes


def test_a_manifest_reports_provenance_coverage_quality_and_time_without_guessing() -> None:
    m = datasets.build(
        export_2019(), source="operator export", provenance="IC Markets demo terminal"
    )
    assert m["format"] == "techi-dataset/1" and len(m["sha256"]) == 64 and m["rows"] == 600
    assert m["coverage"]["years"] == ["2019"] and m["quality"]["duplicates"] == 0
    assert m["time"]["status"] == "TIMEZONE_UNVERIFIED" and m["time"]["first_utc"] is None
    assert (
        m["prices"]["ask"].startswith("unavailable")
        and "never an execution cost" in m["prices"]["bar_spread_points"]["meaning"]
    )
    assert (
        m["classification"]["proposed_class"] == "U"
        and m["classification"]["operator_decision_required"] is True
    )
    ruled = datasets.build(export_2019(), source="s", provenance="p", timezone_rule="fixed_+02")
    assert ruled["time"]["status"] == "VERIFIED_RULE_SUPPLIED" and ruled["time"][
        "first_utc"
    ].startswith("2019-06")
    assert ruled["classification"]["proposed_class"] == "D"  # inside the reserved HistData D span (2026-12-03)
    assert ruled["classification"]["llm_exposure"] == "pretraining_possible"
    with pytest.raises(datasets.DatasetRefused):
        datasets.build(export_2019(), source="s", provenance="p", timezone_rule="gmt+7_guess")


def test_previous_exposure_makes_older_data_contaminated_not_independent() -> None:
    used = [
        {
            "kind": "factory_dataset",
            "ref": "x",
            "start": "2019-06-10T00:00:00+00:00",
            "end": "2019-06-20T00:00:00+00:00",
        }
    ]
    m = datasets.build(
        export_2019(), source="s", provenance="p", timezone_rule="fixed_+02", exposure=used
    )
    assert (
        m["classification"]["proposed_class"] == "C"
        and m["classification"]["exposed_by"][0]["ref"] == "x"
    )
    d = export_at(datetime(2024, 6, 14, 20, 0, tzinfo=UTC), n=300)
    assert (
        datasets.build(d, source="s", provenance="p", timezone_rule="fixed_+02")["classification"][
            "proposed_class"
        ]
        == "D"
    )


def test_a_file_mixing_spans_is_never_proposed_as_validation() -> None:
    """H1-D1 G6: a file that mixes registered spans with unclassified time, or V with another class, is proposed U
    (trim it to one span); inside V it is V; wholly outside every span it stays V_candidate."""

    def proposed(a: str, b: str) -> str:
        return str(datasets.classify_proposal(datetime.fromisoformat(a).replace(tzinfo=UTC),
                                              datetime.fromisoformat(b).replace(tzinfo=UTC), [])["proposed_class"])  # fmt: skip

    assert proposed("2021-12-01T00:00", "2023-12-29T21:55") == "U"  # D + embargo + V
    assert proposed("2021-12-20T00:00", "2022-01-02T00:00") == "U"  # D + embargo (was V_candidate)
    assert proposed("2023-11-20T00:00", "2024-02-01T00:00") == "U"  # V + factory IS
    assert proposed("2022-01-03T00:00", "2023-01-31T21:55") == "V"  # export V1
    assert proposed("2023-08-02T00:00", "2023-12-29T21:55") == "V"  # export V2
    # MCI (2026-12-14): 2010-2017 is the reserved confirmatory span E (and its embargo): never a V candidate
    assert proposed("2017-06-01T00:00", "2017-07-01T00:00") == "E"
    assert proposed("2009-06-01T00:00", "2009-07-01T00:00") == "V_candidate"
    assert proposed("2024-03-01T00:00", "2024-05-01T00:00") == "D"


def test_the_host_command_inspects_offline_and_registers_only_with_execute(
    tmp_path: Path, capsys: Any
) -> None:
    f = tmp_path / "XAUUSD_M5_2019.csv"
    f.write_bytes(export_2019())
    assert cli(["research-data", "inspect", "--file", str(f)]) == 0
    assert '"classification": "U"' in capsys.readouterr().out
    late = tmp_path / "XAUUSD_ticks_20261123.csv"
    late.write_bytes(b"never read")
    assert cli(["research-data", "inspect", "--file", str(late)]) == 3


def test_a_file_called_synthetic_must_say_so_itself(tmp_path: Path, capsys: Any) -> None:
    """The worker reads the label from the file: a synthetic file without it would count as development data."""
    f = tmp_path / "XAUUSD_M5_2019.csv"
    f.write_bytes(export_2019())
    command = ["research-data", "inspect", "--file", str(f), "--source"]
    assert cli([*command, "Synthetic bars"]) == 3
    assert "synthetic_not_declared" in capsys.readouterr().err
    assert cli([*command, "operator export"]) == 0
    f.write_bytes(b"# source=synthetic\n" + export_2019())
    assert cli([*command, "synthetic"]) == 0


# ---------------------------------------------------------------------------- cost register
def _profile(**change: Any) -> dict[str, Any]:
    unavailable = {"value": None, "basis": "unavailable"}
    body = {
        "name": "IC Raw 2019 (historical)", "account": {"broker": "IC Markets", "server": "ICMarketsSC-Demo", "type": "raw",
                                                         "currency": "USD", "leverage": 500},
        "spread_by_session": {"london": unavailable, "new_york": unavailable},
        "components": {
            "commission_per_lot_round_turn": {"value": 7.0, "unit": "USD", "basis": "modeled",
                                              "assumption": "public price 3.50 per side, not verified on a statement"},
            "slippage_points": {"value": 5, "unit": "points", "basis": "modeled", "assumption": "conservative 0.05 USD per fill"},
            "latency_ms": {"value": 250, "unit": "ms", "basis": "modeled", "assumption": "terminal to server round trip"},
            "swap_long_points": unavailable, "swap_short_points": unavailable},
        "scenarios": dict(costs.STANDARD_SCENARIOS),
    }  # fmt: skip
    body.update(change)
    return body


def test_the_cost_register_separates_observed_modeled_and_unavailable(client: TestClient) -> None:
    ok = client.post(f"{API}/cost-profiles", json={**_profile(), **reauth(client)})
    assert ok.status_code == 201, ok.text
    bad_cases = [
        _profile(
            spread_by_session={"london": {"value": 12, "basis": "unavailable"}}
        ),  # an unavailable value is null
        _profile(
            spread_by_session={
                "london": {"value": 12, "unit": "points", "basis": "observed", "period": "2019"}
            }
        ),
        _profile(scenarios={"cheap": {"spread_multiplier": 0.5}}),  # a stress never lowers a cost
        _profile(account={"server": "x", "type": "vip"}),
        _profile(components={**_profile()["components"],  # a modeled zero commission on a Raw account (OD-33)
                             "commission_per_lot_round_turn": {"value": 0, "unit": "USD", "basis": "modeled",
                                                               "assumption": "assume no commission at all here"}}),
    ]
    for body in bad_cases:
        response = client.post(f"{API}/cost-profiles", json={**body, **reauth(client)})
        assert response.status_code == 422, (body, response.text)
    # OD-33 C: a Standard account has no per-lot commission, so a stated modeled zero is accepted for it only
    standard = _profile(name="IC Standard (modeled)",
                        account={"broker": "IC Markets", "server": "ICMarketsSC-Demo", "type": "standard",
                                 "currency": "USD", "leverage": 500},
                        components={**_profile()["components"],
                                    "commission_per_lot_round_turn": {"value": 0, "unit": "USD", "basis": "modeled",
                                    "assumption": "Standard accounts charge no per-lot commission (spread markup)"}})
    assert client.post(f"{API}/cost-profiles", json={**standard, **reauth(client)}).status_code == 201
    listed = client.get(f"{API}/cost-profiles").json()
    assert len(listed["profiles"]) == 2 and "combined_stress" in listed["scenarios"]


def test_observed_session_spreads_come_from_ticks_only() -> None:
    ticks = [
        (datetime(2019, 6, 12, 9, m, tzinfo=UTC), 1340.10, 1340.30 + m / 100) for m in range(10)
    ]
    out = costs.session_spreads(ticks, point=0.01, source="a" * 64, period="2019-06-12")
    assert out["london"]["basis"] == "observed" and out["london"]["ticks"] == 10
    assert out["asia"] == {"value": None, "basis": "unavailable"}


# ---------------------------------------------------------------------------- v2 protocol
def test_the_first_v2_protocol_is_a_blocked_draft(client: TestClient) -> None:
    skeleton = client.get(f"{API}/protocols").json()
    assert (
        skeleton["skeleton"]["profile"] == "DEPLOYMENT_PARITY" and skeleton["gates"] == prereg.GATES
    )
    # stage 2 (2026-12-12): a validation span is eligible, so it is no longer a skeleton blocker
    assert not any("validation span" in b for b in skeleton["skeleton_blockers"])
    draft = prereg.first_v2_draft(strategy_version="a" * 64, n_raw=271, cost_profile="cp-0001",
                                  hypotheses=[{"key": "h-0001", "prediction": {"metric": "summary.expectancy",
                                               "direction": "at_least", "size": 0}, "falsification": "negative on V"}])  # fmt: skip
    stored = client.post(f"{API}/protocols", json={"protocol": draft, **reauth(client)})
    assert stored.status_code == 201, stored.text
    content = stored.json()["content"]
    assert content["status"] == "draft" and content["executable"] is False and content["blockers"]
    for change in ({"gates": {**prereg.GATES, "G4_dsr": "DSR >= 0.5"}}, {"profile": "RESEARCH"},
                   {"datasets": {**draft["datasets"], "validation": [{"dataset": "x", "span_id": "xauusd-holdout", "class": "H"}]}},
                   {"power": {**draft["power"], "go_no_go": "go", "power": 0.4}}):  # fmt: skip
        refused = client.post(
            f"{API}/protocols", json={"protocol": {**draft, **change}, **reauth(client)}
        )
        assert refused.status_code == 422, (change, refused.text)


def test_dataset_routes_report_what_is_missing(client: TestClient) -> None:
    body = client.get(f"{API}/datasets").json()
    assert body["datasets"] == [] and body["historical_2018_2023"] == []
    assert "OD-34" in body["blocked"]["historical_data"]
    assert client.get(f"{API}/datasets/ds-{'0' * 16}").status_code == 404
