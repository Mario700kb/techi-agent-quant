"""H7 swap / financing model of the cost-profile layer: ``techi-symbol-spec/1`` and ``techi-financing-model/2``.

A swing position pays (or earns) the broker's swap at every rollover it is held across. The research engine already
charges it (``research_engine.engine``: at server midnight by the recorded time-zone rule, Wednesday x3) when the staged
``techi-research-costs/2`` carries swap points; this module only decides WHAT may be put there, from a DOCUMENTED broker
specification, never an estimate:

* ``techi-symbol-spec/1``: ONE captured MT5 symbol specification with its provenance (broker company, server, symbol,
  capture time, the source and its sha256). The field names are the MT5 script's (``tools/mt5/TechiFactoryExport.mq5``
  header): ``swap_mode``, ``swap_long``, ``swap_short``, ``swap_rollover3days``, ``point``, ``digits``,
  ``contract_size``, ``tick_size``, ``tick_value``, ``currency_profit``, ``company``, ``server``, ``symbol``,
  ``exported_server_time``, ``exported_gmt``. Sources: an export's ``#`` header (read up to the first bar row: no bar is
  ever read, so the hold-out stays closed) or a registered research dataset's ``symbol_spec_at_export`` (recorded at
  registration). Its identity is the sha256 of its canonical JSON.
* ``techi-financing-model/1``: the block a ``techi-cost-profile/3`` carries as ``financing``. One snapshot of the CURRENT
  specification is all a broker exports: historical swap rates are ``unavailable`` and never estimated, so the only
  application is ``constant_current_specification`` (the captured rates applied to the whole history), labelled as such
  in the profile, the cost facts, the style availability record and every staged costs file (evidence).

OD-55 (2026-12-27): ``techi-financing-model/2`` charges 7 nights a week (``techi-swap-nights/2``: one at each server
midnight that ends a weekday, three on the broker's triple day) and takes the triple day from the specification.
``/1`` charged the Saturday and Sunday midnights too, on top of the triple day: 9 nights for a position held over a
weekend. ``/1`` stays valid so that recorded results reproduce; no new campaign may use it (``superseded``).

Refused (exact reason, never converted by assumption): a swap mode other than DISABLED / POINTS (money, interest and
reopen modes need data the specification does not carry), a triple-swap day on a weekend (``/1``: other than Wednesday), a
specification of another server than the profile's account (one broker's swap is never used for another).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, Final

SPEC_FORMAT: Final = "techi-symbol-spec/1"
MODEL_FORMAT: Final = "techi-financing-model/2"
MODEL_V1: Final = "techi-financing-model/1"
SWAP_NIGHTS: Final = "techi-swap-nights/2"
APPLICATION: Final = "constant_current_specification"
HISTORICAL_RATES: Final = "unavailable"
SWAP_KEYS: Final = ("swap_long_points", "swap_short_points")
#: a modeled stress on the financing (``swap_cost_multiplier`` >= 1): a swap cost (negative) grows, a swap credit
#: (positive) shrinks by the same factor; never lowers a cost. Added by ``with_financing`` to the profile it builds.
SWAP_STRESS: Final = {"swap_stress": {"swap_cost_multiplier": 2.0}}
SOURCE_KINDS: Final = ("mt5_export_header", "research_dataset_manifest")
#: MT5 ENUM_SYMBOL_SWAP_MODE
SWAP_MODES: Final = {0: "SYMBOL_SWAP_MODE_DISABLED", 1: "SYMBOL_SWAP_MODE_POINTS", 2: "SYMBOL_SWAP_MODE_CURRENCY_SYMBOL",
                     3: "SYMBOL_SWAP_MODE_CURRENCY_MARGIN", 4: "SYMBOL_SWAP_MODE_CURRENCY_DEPOSIT",
                     5: "SYMBOL_SWAP_MODE_INTEREST_CURRENT", 6: "SYMBOL_SWAP_MODE_INTEREST_OPEN",
                     7: "SYMBOL_SWAP_MODE_REOPEN_CURRENT", 8: "SYMBOL_SWAP_MODE_REOPEN_BID"}  # fmt: skip
SUPPORTED_SWAP_MODES: Final = (0, 1)
#: MT5 ENUM_DAY_OF_WEEK (Sunday = 0): the research engine charges the triple swap on Wednesday
#: (``engine.Costs.triple_swap_weekday`` 2 with Monday = 0); ``techi-research-costs/2`` carries no other day
ENGINE_TRIPLE_SWAP_DAY: Final = 3
DAYS: Final = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
#: the MT5 header fields a specification is built from (the script's names)
NUMBER_FIELDS: Final = (
    "point",
    "contract_size",
    "tick_size",
    "tick_value",
    "swap_long",
    "swap_short",
)
INTEGER_FIELDS: Final = ("digits", "swap_mode", "swap_rollover3days")
TEXT_FIELDS: Final = ("company", "server", "symbol", "currency_profit")
HEADER_FIELDS: Final = (*TEXT_FIELDS, *INTEGER_FIELDS, *NUMBER_FIELDS, "exported_server_time", "exported_gmt",
                        "terminal_build", "exporter")  # fmt: skip
MAX_HEADER_LINES: Final = 200


class FinancingError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def canonical(doc: Any) -> str:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(doc: Any) -> str:
    return hashlib.sha256(canonical(doc).encode()).hexdigest()


# ---------------------------------------------------------------------------- techi-symbol-spec/1
def read_header(lines: Iterable[bytes]) -> tuple[dict[str, str], bytes]:
    """The ``# key=value`` lines of an MT5 export (or any captured specification file in that form), up to the first
    line that is not a header line: that line and everything after it are never read. Returns the fields and the exact
    header bytes (their sha256 is the specification's source identity)."""
    out: dict[str, str] = {}
    raw = b""
    for n, line in enumerate(lines):
        if n >= MAX_HEADER_LINES:
            break
        text = line[3:] if n == 0 and line[:3] == b"\xef\xbb\xbf" else line
        if not text.startswith(b"#"):
            break
        raw += line
        body = text.decode("utf-8", "replace").strip().lstrip("#").strip()
        key, sep, value = body.partition("=")
        if sep and key.strip():
            out[key.strip()] = value.strip()
    return out, raw


def unbuffered_lines(fd: int) -> Iterator[bytes]:
    """The lines of file descriptor ``fd`` read ONE byte at a time (no read-ahead buffer), ending at the first byte of
    the first line that is not a ``#`` header line: with ``read_header`` no byte of a bar row past its first is read
    (the operator may pipe a whole export whose bars reach the protected window)."""
    import os

    line = b""
    while True:
        byte = os.read(fd, 1)
        if not byte:
            if line:
                yield line
            return
        if not line and byte not in (b"#", b"\xef", b"\xbb", b"\xbf"):
            yield byte  # the first byte of the first non-header line: read_header stops here
            return
        line += byte
        if byte == b"\n":
            yield line
            line = b""


def _number(name: str, value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise FinancingError("spec_invalid", f"{name}: a number, not {value!r}") from None
    if not math.isfinite(out):
        raise FinancingError("spec_invalid", f"{name}: a finite number")
    return out


def _integer(name: str, value: Any) -> int:
    number = _number(name, value)
    if number != int(number):
        raise FinancingError("spec_invalid", f"{name}: an integer, not {value!r}")
    return int(number)


def spec_from_fields(fields: Mapping[str, Any], *, source_kind: str, source_sha256: str | None,
                     dataset_key: str | None = None) -> dict[str, Any]:  # fmt: skip
    """A ``techi-symbol-spec/1`` from the MT5 script's fields (strings or numbers). Every swap and contract field is
    required: a missing one is refused, never filled."""
    if source_kind not in SOURCE_KINDS:
        raise FinancingError("spec_invalid", f"source kind: one of {', '.join(SOURCE_KINDS)}")
    missing = [
        k for k in (*TEXT_FIELDS, *INTEGER_FIELDS, *NUMBER_FIELDS) if fields.get(k) in (None, "")
    ]
    if missing:
        raise FinancingError(
            "spec_incomplete",
            f"the specification has no {', '.join(missing)}: nothing is estimated",
        )
    if not (fields.get("exported_server_time") or fields.get("exported_gmt")):
        raise FinancingError("spec_incomplete", "the specification has no capture time (exported_server_time or "
                                                "exported_gmt)")  # fmt: skip
    spec = {
        "format": SPEC_FORMAT,
        "source": {"kind": source_kind, "sha256": source_sha256, "dataset_key": dataset_key,
                   "exporter": fields.get("exporter") or None, "terminal_build": fields.get("terminal_build") or None},
        "broker": {"company": str(fields["company"]), "server": str(fields["server"])},
        "symbol": str(fields["symbol"]),
        "captured_at": {"server_time": fields.get("exported_server_time") or None,
                        "gmt": fields.get("exported_gmt") or None},
        "contract": {"digits": _integer("digits", fields["digits"]), "point": _number("point", fields["point"]),
                     "contract_size": _number("contract_size", fields["contract_size"]),
                     "tick_size": _number("tick_size", fields["tick_size"]),
                     "tick_value": _number("tick_value", fields["tick_value"]),
                     "currency_profit": str(fields["currency_profit"])},
        "swap": {"swap_mode": _integer("swap_mode", fields["swap_mode"]),
                 "swap_long": _number("swap_long", fields["swap_long"]),
                 "swap_short": _number("swap_short", fields["swap_short"]),
                 "swap_rollover3days": _integer("swap_rollover3days", fields["swap_rollover3days"])},
    }  # fmt: skip
    validate_spec(spec)
    return spec


def spec_from_header(header: Mapping[str, str], raw: bytes) -> dict[str, Any]:
    """From an export's ``#`` header (``read_header``): the source sha256 is that of the header bytes read."""
    return spec_from_fields(
        header, source_kind="mt5_export_header", source_sha256=hashlib.sha256(raw).hexdigest()
    )


def spec_from_manifest(manifest: Mapping[str, Any], *, key: str) -> dict[str, Any]:
    """From a registered research dataset (``techi-dataset/*`` manifest): its ``symbol_spec_at_export`` and broker,
    recorded from the export header at registration. A third-party feed has no broker specification (refused)."""
    if manifest.get("source_kind") != "mt5_export":
        raise FinancingError("spec_unavailable", f"dataset {key} is a {manifest.get('source_kind')} feed: it carries no "
                                                 "broker symbol specification")  # fmt: skip
    sym = dict(manifest.get("symbol_spec_at_export") or {})
    broker = manifest.get("broker") or {}
    fields = {**sym, "company": broker.get("company"), "server": broker.get("server"),
              "exported_server_time": sym.pop("as_of_server", None), "exporter": broker.get("exporter"),
              "terminal_build": broker.get("terminal_build")}  # fmt: skip
    return spec_from_fields(fields, source_kind="research_dataset_manifest", source_sha256=str(manifest.get("sha256")),
                            dataset_key=key)  # fmt: skip


def validate_spec(spec: Any) -> dict[str, Any]:
    """The closed ``techi-symbol-spec/1`` schema (refuses anything unknown, missing or of the wrong type)."""

    def closed(obj: Any, keys: set[str], where: str) -> dict[str, Any]:
        if not isinstance(obj, dict) or set(obj) != keys:
            raise FinancingError("spec_invalid", f"{where}: exactly {sorted(keys)}")
        return obj

    s = closed(
        spec,
        {"format", "source", "broker", "symbol", "captured_at", "contract", "swap"},
        SPEC_FORMAT,
    )
    if s["format"] != SPEC_FORMAT:
        raise FinancingError("spec_invalid", f"format must be {SPEC_FORMAT}")
    src = closed(
        s["source"], {"kind", "sha256", "dataset_key", "exporter", "terminal_build"}, "source"
    )
    if src["kind"] not in SOURCE_KINDS or not (
        isinstance(src["sha256"], str) and len(src["sha256"]) == 64
    ):
        raise FinancingError(
            "spec_invalid", "source: a known kind and the sha256 of the captured source"
        )
    broker = closed(s["broker"], {"company", "server"}, "broker")
    if not all(isinstance(broker[k], str) and broker[k] for k in broker) or not (
        isinstance(s["symbol"], str) and s["symbol"]
    ):
        raise FinancingError("spec_invalid", "broker company, server and symbol: non-empty text")
    at = closed(s["captured_at"], {"server_time", "gmt"}, "captured_at")
    if not any(isinstance(v, str) and v for v in at.values()):
        raise FinancingError("spec_invalid", "captured_at: the capture time (server time or GMT)")
    c = closed(s["contract"], {"digits", "point", "contract_size", "tick_size", "tick_value", "currency_profit"},
               "contract")  # fmt: skip
    for k in ("point", "contract_size", "tick_size", "tick_value"):
        if not isinstance(c[k], int | float) or isinstance(c[k], bool) or not c[k] > 0:
            raise FinancingError("spec_invalid", f"contract.{k}: a positive number")
    sw = closed(s["swap"], {"swap_mode", "swap_long", "swap_short", "swap_rollover3days"}, "swap")
    if sw["swap_mode"] not in SWAP_MODES or sw["swap_rollover3days"] not in range(7):
        raise FinancingError(
            "spec_invalid", "swap: an MT5 swap mode (0..8) and a triple-swap day (0..6)"
        )
    if not all(isinstance(sw[k], int | float) and not isinstance(sw[k], bool) and math.isfinite(sw[k])
               for k in ("swap_long", "swap_short")):  # fmt: skip
        raise FinancingError("spec_invalid", "swap_long / swap_short: numbers")
    return s


def spec_problems(spec: Mapping[str, Any], fmt: str = MODEL_FORMAT) -> list[str]:
    """Why a valid specification cannot be applied by the research engine (empty = applicable)."""
    sw, out = spec["swap"], []
    if sw["swap_mode"] not in SUPPORTED_SWAP_MODES:
        out.append(f"swap_mode {sw['swap_mode']} ({SWAP_MODES[sw['swap_mode']]}) is not modeled: only points or a "
                   "disabled swap are applied as captured (a money, interest or reopen swap would need a conversion "
                   "the specification does not document)")  # fmt: skip
    if fmt == MODEL_FORMAT:
        if sw["swap_mode"] != 0 and sw["swap_rollover3days"] not in range(1, 6):
            out.append(f"the triple swap is on {DAYS[sw['swap_rollover3days']]}: no night ends a trading day there")
    elif sw["swap_mode"] != 0 and sw["swap_rollover3days"] != ENGINE_TRIPLE_SWAP_DAY:
        out.append(f"the triple swap is on {DAYS[sw['swap_rollover3days']]}; the research engine charges it on "
                   f"{DAYS[ENGINE_TRIPLE_SWAP_DAY]} (techi-research-costs/2 carries no other day)")  # fmt: skip
    return out


# ---------------------------------------------------------------------------- techi-financing-model/2 (and /1)
def _captured(spec: Mapping[str, Any]) -> str:
    at = spec["captured_at"]
    return f"{at['gmt']} GMT" if at.get("gmt") else f"{at['server_time']} server time"


def points(spec: Mapping[str, Any]) -> tuple[float, float]:
    """(long, short) swap points per lot per night as charged: a disabled swap is zero."""
    sw = spec["swap"]
    if sw["swap_mode"] == 0:
        return 0.0, 0.0
    return float(sw["swap_long"]), float(sw["swap_short"])


def model(spec: Mapping[str, Any], fmt: str = MODEL_FORMAT) -> dict[str, Any]:
    """The ``financing`` block of a cost profile, deterministic from the specification (validation recomputes it)."""
    validate_spec(spec)
    problems = spec_problems(spec, fmt)
    if problems:
        raise FinancingError("spec_unsupported", "; ".join(problems))
    b, sym, day = spec["broker"], spec["symbol"], spec["swap"]["swap_rollover3days"]
    if fmt == MODEL_V1 or day not in range(1, 6):  # /1 knows Wednesday only; a disabled swap has no triple day
        day = ENGINE_TRIPLE_SWAP_DAY
    return {
        "format": fmt, "application": APPLICATION, "historical_rates": HISTORICAL_RATES,
        "spec_sha256": sha256(spec), "spec": dict(spec),
        "swap_mode": SWAP_MODES[spec["swap"]["swap_mode"]], "unit": "points per lot per night",
        "rollover": "server_midnight_by_timezone_rule", "triple_swap_day": DAYS[day],
        **({"nights": SWAP_NIGHTS, "nights_per_week": 7, "holidays": "not modelled: the broker's shifted nights have no history"}
           if fmt == MODEL_FORMAT else {}),
        "limitation": f"constant current-specification assumption: the {sym} swap of {b['company']} {b['server']} "
                      f"captured {_captured(spec)} is applied to the whole history; historical swap rates are "
                      "unavailable and never estimated",
    }  # fmt: skip


def components(block: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The profile's swap components of a financing block (modeled, with the stated assumption)."""
    long_pts, short_pts = points(block["spec"])
    note = f"{block['limitation']} (techi-symbol-spec/1 {block['spec_sha256'][:12]})"
    return {"swap_long_points": {"value": long_pts, "unit": "points", "basis": "modeled", "assumption": note},
            "swap_short_points": {"value": short_pts, "unit": "points", "basis": "modeled", "assumption": note}}  # fmt: skip


def validate(block: Any, *, server: Any, comps: Mapping[str, Any]) -> None:
    """A profile's ``financing``: exactly the model of its specification, of the profile's own server, with the swap
    components it implies. Raises ``FinancingError``."""
    if not isinstance(block, dict) or block.get("format") not in (MODEL_FORMAT, MODEL_V1):
        raise FinancingError("financing_invalid", f"financing: a {MODEL_FORMAT} block")
    spec = validate_spec(block.get("spec"))
    if model(spec, block["format"]) != block:
        raise FinancingError("financing_invalid", "financing: exactly the model of its specification (application "
                                                  f"{APPLICATION}, historical rates {HISTORICAL_RATES})")  # fmt: skip
    if spec["broker"]["server"] != server:
        raise FinancingError("financing_server", f"the specification is of {spec['broker']['server']}, the profile's "
                                                 f"account of {server}: one broker's swap is never used for another")  # fmt: skip
    for key, value in components(block).items():
        have = comps.get(key) or {}
        if (
            have.get("basis") != "modeled"
            or have.get("value") != value["value"]
            or have.get("unit") != "points"
        ):
            raise FinancingError("financing_components", f"{key}: the modeled {value['value']} points of the "
                                                         "specification")  # fmt: skip


def with_financing(
    profile: Mapping[str, Any], block: Mapping[str, Any], *, name: str | None = None
) -> dict[str, Any]:
    """A NEW profile content: ``profile`` (a registered ``techi-cost-profile/3`` content) with the financing block, its
    swap components and the ``swap_stress`` scenario. The source profile is never changed."""
    out: dict[str, Any] = json.loads(
        json.dumps({k: v for k, v in profile.items() if k != "format"})
    )
    out["financing"] = json.loads(json.dumps(block))
    out["components"] = {**out.get("components", {}), **components(block)}
    out["scenarios"] = {**out.get("scenarios", {}), **json.loads(json.dumps(SWAP_STRESS))}
    if name is not None:
        out["name"] = name
    return out


def superseded(doc: Mapping[str, Any]) -> bool:
    """A financed profile of ``/1``: its results are kept, a NEW campaign needs a ``/2`` profile."""
    block = doc.get("financing")
    return isinstance(block, Mapping) and block.get("format") == MODEL_V1


def facts(doc: Mapping[str, Any]) -> dict[str, Any]:
    """The financing part of ``campaigns.cost_facts`` ({} without a financing block: the earlier facts unchanged)."""
    block = doc.get("financing")
    if not isinstance(block, Mapping):
        return {}
    spec = block.get("spec") or {}
    return {"swap_model": block.get("format"), "swap_superseded": superseded(doc), "swap_application": block.get("application"), "swap_historical_rates": block.get("historical_rates"),
            "swap_limitation": block.get("limitation"),
            "swap_spec": {"sha256": block.get("spec_sha256"), "broker": (spec.get("broker") or {}).get("company"),
                          "server": (spec.get("broker") or {}).get("server"), "symbol": spec.get("symbol"),
                          "captured_at": spec.get("captured_at"), "source": spec.get("source")},
            "swap_stress_scenarios": sorted(k for k, s in (doc.get("scenarios") or {}).items()
                                            if isinstance(s, Mapping) and "swap_cost_multiplier" in s)}  # fmt: skip
