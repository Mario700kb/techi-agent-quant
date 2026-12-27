"""The local report of a COMEX study, for the operator (Albanian). It holds figures derived from CME data: it is written beside the result on the
operator's computer and never printed (``research.comex.GRANTS``)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def _n(x: Any) -> str:
    return "-" if x is None else f"{x:.3f}" if isinstance(x, float) else str(x)


def _table(head: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(_n(x) for x in r) + " |" for r in rows), ""]


def text(body: Mapping[str, Any]) -> str:
    d = body["decisions"]
    out = ["# Rezultatet e provës COMEX", "", "**Vetëm në këtë kompjuter. Përmban shifra të nxjerra nga të dhënat CME: mos ia jep një modeli AI të hostuar.**", "",
           f"Plani `{body['plan_sha256']}`. Të gjitha shifrat janë në ATR. Një GO është propozim për kontroll mbi 2020, jo strategji e validuar.", "",
           "## Verdikti", ""]  # fmt: skip
    if body.get("standing") == "EXPLORATORY":
        out[4:4] = ["**Ekzekutim eksplorues: një kontroll i detyrueshëm i të dhënave dështoi (gusht 2025). Nuk është validim i protokollit fillestar.**", ""]
    if d["void"]:
        out += ["**VOID: kontrolli negativ kaloi, metoda është e gabuar dhe asnjë verdikt nuk vlen.**", ""]
    out += _table(["Hipoteza", "Verdikti", "Horizontet që kaluan (min)"],
                  [(k, v["verdict"], ", ".join(map(str, v["passed_minutes"])) or "-") for k, v in d["factors"].items()])  # fmt: skip
    out += _table(["Filtri", "Verdikti", "Sinjale"], [(k, "VOID" if d["void"] else v["verdict"], v["decisions"]) for k, v in body["filter"].items()])
    out += ["## Çdo rresht", "", "Bruto = lëvizja në drejtimin e sinjalit. Avantazhi = bruto minus lëvizja e zakonshme e së njëjtës orë. Përtej çmimit = "
            "avantazhi kundrejt qirinjve ku çmimi kishte lëvizur njësoj.", ""]  # fmt: skip
    out += _table(
        ["Hipoteza", "Min", "Periudha", "Ngjarje", "Seanca të pavarura", "Bruto", "Avantazhi", "Kufiri i poshtëm", "Neto bazë", "Neto e rënduar", "Përtej çmimit",
         "Përtej çmimit, neto", "1 min më vonë", "Kontrollet që ranë"],
        [(r["factor"], r["minutes"], w, r["n_events"], r["n_eff"], r["gross"], r["edge"], r["edge_ci_low"], r["net_base"], r["net_combined_stress"],
          r["price"]["edge"], r["price"]["net_combined_stress"], r["late_edge"], ", ".join(k for k, ok in r["confirm"].items() if not ok) or "-")
         for w, rows in body["rows"].items() for r in rows])  # fmt: skip
    out += ["## Vetëm çmimi, në kushte të njëjta", ""]
    out += _table(["Min", "Periudha", "Ngjarje", "Bruto", "Avantazhi", "Kufiri i poshtëm", "Neto e rënduar"],
                  [(r["minutes"], w, r["n_events"], r["gross"], r["edge"], r["edge_ci_low"], r["net_combined_stress"])
                   for w, rows in body["price_only"].items() for r in rows])  # fmt: skip
    out += ["## Filtri i sinjaleve ekzistuese", ""]
    out += _table(["Sinjalet", "Testi", "Të ndryshuara", "Të mbajtura minus të lëna", "p e korrigjuar", "1 min më vonë: p", "Përtej çmimit: p"],
                  [(k, t, x["changed"], x["kept_minus_dropped_atr"]["estimate"], x["p_adjusted"], v["one_minute_later"]["runs"][0]["tests"][t]["p_adjusted"],
                    v["price"][t]["p"]) for k, v in body["filter"].items() for t, x in v["on_time"]["runs"][0]["tests"].items()])  # fmt: skip
    if body.get("decay"):
        out += ["## Sa shpejt humb vlera e sinjalit", "", "Avantazhi kur hyrja vonohet 0, 1, 2 ose 3 minuta, dhe kostoja bazë si pjesë e lëvizjes së zakonshme.", ""]
        out += _table(["Hipoteza", "Min", "Periudha", "Ngjarje", "0", "1", "2", "3", "Kosto / lëvizje"],
                      [(r["factor"], r["minutes"], w, r["n"], *(r["edge"][str(k)] for k in range(4)), r["cost_share"])
                       for w, rows in body["decay"].items() for r in rows])  # fmt: skip
    out += ["## Ndarjet", "", "Vetëm përshkrim. Asnjë ndarje nuk e ndryshon verdiktin dhe nuk bëhet rregull mbi këto të dhëna. `*` = më pak se 30 ngjarje.", ""]
    out += _table(["Hipoteza", "Min", "Periudha", "Ndarja", "Pjesa", "Ngjarje", "Avantazhi", "Neto e rënduar"],
                  [(r["factor"], r["minutes"], w, kind, part, f"{x['n']}{'*' if x['few'] else ''}", x["edge"], x["net_combined_stress"])
                   for w, rows in body["rows"].items() for r in rows for kind, parts in r["splits"].items() for part, x in parts.items()])  # fmt: skip
    return "\n".join(out)
