"""The looks of LAB studies (``techi-lab-look/1``, ``docs/evidence/ledger/LAB_LOOKS.jsonl``): read, checked and added up.

A study on the operator's computer is no row of the production database, so ``research.trial_ledger`` does not know it: the
binding N_sel leaves it out. This module says by how much. It is read only, changes no count and no gate of the factory reads it;
whether the looks bind there is the operator's decision. The next multi-asset plan is corrected for them (``multi_asset.started``), so
every line of a study is written right after its run. ``uncounted`` names a plan that was started and has no line yet: a run that broke is
used up and counts too.

A line of a COMEX study holds verdicts and counts only, never a figure of the data (the exchange's terms): the file is in Git.

    python -m maq_api.research.lab_looks docs/evidence/ledger
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

FORMAT: Final = "techi-lab-look/1"
FILE: Final = "LAB_LOOKS.jsonl"
REQUIRED: Final = ("at", "study", "plan_sha256", "commit", "hypothesis", "verdict", "span", "n_sel", "n_raw", "in_production_ledger")
#: a line of a study on COMEX data: these fields and nothing else
RESTRICTED: Final = frozenset({"format", *REQUIRED, "verdicts", "result_sha256"})
_WORD: Final = re.compile(r"[A-Za-z_ -]{2,40}")  # a verdict; a digit would be a figure


class LookRefused(ValueError):
    """A line that cannot be counted as it stands."""


def _check(row: Any) -> dict[str, Any]:
    if not isinstance(row, dict) or row.get("format") != FORMAT:
        raise LookRefused(f"not a {FORMAT} line")
    if missing := [k for k in REQUIRED if k not in row]:
        raise LookRefused(f"{', '.join(missing)} missing")
    if any(type(row[k]) is not int or row[k] < 0 for k in ("n_sel", "n_raw")) or row["n_raw"] < row["n_sel"]:
        raise LookRefused("n_sel and n_raw are counts, and every selection unit was executed")
    if type(row["in_production_ledger"]) is not bool or not re.fullmatch(r"[0-9a-f]{64}", str(row["plan_sha256"])):
        raise LookRefused("in_production_ledger is true or false and plan_sha256 a sha256")
    if "comex" in str(row["study"]):
        words = [row["verdict"], *(row.get("verdicts") or {}).values()]
        if set(row) - RESTRICTED or any(not isinstance(w, str) or not _WORD.fullmatch(w) for w in words):
            raise LookRefused("a COMEX study is recorded by verdicts and counts only")
    return row


def read(lines: Iterable[str]) -> list[dict[str, Any]]:
    """Every line, checked. One hypothesis of one plan is recorded once."""
    out, seen = [], set()
    for number, text in enumerate(lines, 1):
        if not text.strip():
            continue
        try:
            row = _check(json.loads(text))
            key = (row["study"], row["plan_sha256"], row["hypothesis"])
            if key in seen:
                raise LookRefused("recorded twice")
        except ValueError as error:
            raise LookRefused(f"line {number}: {error}") from None
        seen.add(key)
        out.append(row)
    return out


def totals(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """The looks the production ledger does not hold, per study and together."""
    studies: dict[str, dict[str, int]] = {}
    for r in rows:
        if not r["in_production_ledger"]:
            mine = studies.setdefault(str(r["study"]), {"n_sel": 0, "n_raw": 0})
            mine["n_sel"] += r["n_sel"]
            mine["n_raw"] += r["n_raw"]
    return {"n_sel": sum(x["n_sel"] for x in studies.values()), "n_raw": sum(x["n_raw"] for x in studies.values()), "studies": studies}


def programme(ledger: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """The production count (``trial_ledger``) and the LAB looks side by side; reported, never binding."""
    lab = totals(rows)
    return {"production": {k: int(ledger[k]) for k in ("n_sel", "n_raw")}, "lab": {k: lab[k] for k in ("n_sel", "n_raw")},
            "programme": {k: int(ledger[k]) + lab[k] for k in ("n_sel", "n_raw")}, "binding": "production n_sel (OD-39)"}  # fmt: skip


def uncounted(rows: Iterable[Mapping[str, Any]], marks: Mapping[str, str]) -> list[str]:
    """The start marks (file name -> text) whose plan no line records. An empty mark is a run that broke at once."""
    recorded = {str(r["plan_sha256"]) for r in rows}
    return sorted(name for name in marks if not (plan := re.search(r"[0-9a-f]{64}", name)) or plan.group(0) not in recorded)


def line(printed: Mapping[str, Any], *, study: str, at: str, commit: str) -> str:
    """The one line of a COMEX study from what its run prints (``comex_edge_study.shown``): words and counts. Appending it is
    the operator's step."""
    verdicts = {f"{part}.{k}": v for part, found in sorted(printed.items()) if isinstance(found, Mapping) and part != "trials"
                for k, v in found.items()}  # fmt: skip
    row = {"format": FORMAT, "at": at, "study": study, "plan_sha256": printed["plan_sha256"], "commit": commit, "hypothesis": "whole_plan",
           "verdict": "VOID" if printed["void"] else printed.get("standing") or "SEE_VERDICTS", "verdicts": verdicts, "span": "development",
           "n_sel": printed["trials"]["selection_units"], "n_raw": printed["trials"]["executions"],
           "result_sha256": printed["result_sha256"], "in_production_ledger": False}  # fmt: skip
    return json.dumps(_check(row))


def main(argv: Sequence[str]) -> int:
    place = Path(argv[0])
    rows = read((place / FILE).read_text().splitlines())
    open_ = uncounted(rows, {p.name: p.read_text() for p in place.glob("*.started.jsonl")})
    print(json.dumps({**totals(rows), "uncounted": open_}, indent=1))
    return 1 if open_ else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
