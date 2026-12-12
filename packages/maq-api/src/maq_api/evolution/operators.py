"""SF2-03: structural mutation and crossover over the local grammar (``evolution.grammar``).

Every operator works on a copy of a canonical ``AiCandidateV8`` dict and returns a canonical candidate that passes
``grammar.validate``, or None: an invalid offspring is discarded, never repaired. Deterministic for an equal generator
state; no I/O, no ``eval`` / ``exec``. The offspring is a pure candidate dict (no operator record inside it): the
operator's name is returned beside it by ``mutate_with_name``.
"""

from __future__ import annotations

import copy
import random
from collections.abc import Callable, Mapping
from typing import Any, Final

from maq_api.evolution import grammar as gr
from maq_api.evolution.grammar import Cond, Grammar

OPERATORS: Final = ("point", "operand_swap", "op_flip", "add_condition", "remove_condition", "exit_style",
                    "management_toggle", "time_window", "side_mirror")  # fmt: skip
CROSSOVERS: Final = ("uniform_block", "one_point")

Body = dict[str, Any]


def _step(rng: random.Random, grid: tuple[float, ...], value: float) -> float | None:
    """A neighbouring grid value (one or two steps, either direction); None when the grid has one value."""
    if len(grid) < 2:
        return None
    i = min(range(len(grid)), key=lambda k: (abs(grid[k] - value), k))
    j = i + rng.choice((-2, -1, 1, 2))
    j = max(0, min(len(grid) - 1, j))
    if grid[j] == value:
        j = i - 1 if i > 0 else i + 1
    return grid[j]


def _conditions(d: Body) -> list[tuple[str, int, int, Cond]]:
    """Every condition with its place: ("entry", entry index, condition index) or ("exit", rule index, index)."""
    out = [("entry", i, j, c) for i, e in enumerate(d["entries"]) for j, c in enumerate(e["all"])]
    man = d["exits"].get("management") or {}
    out += [
        ("exit", i, j, c)
        for i, r in enumerate(man.get("exit_when") or [])
        for j, c in enumerate(r["all"])
    ]
    return out


def _sides(d: Body) -> list[str]:
    return [str(e["side"]) for e in d["entries"]]


# --------------------------------------------------------------------------- mutation operators
def _point(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    sites: list[Callable[[], bool]] = []
    for _, _, _, c in _conditions(d):
        right = c.get("right")
        cls = g.classes.get(str(c["left"]), "price")
        if c["op"] == "between":

            def move_between(c: Cond = c) -> bool:
                grid = g.number_grid(str(c["left"]))
                key = rng.choice(("low", "high"))
                new = _step(rng, grid, float(c[key]))
                if new is None:
                    return False
                c[key] = new
                return float(c["low"]) < float(c["high"])

            sites.append(move_between)
        elif isinstance(right, int | float) and not isinstance(right, bool):

            def move_number(c: Cond = c) -> bool:
                new = _step(rng, g.number_grid(str(c["left"])), float(c["right"]))
                c["right"] = new
                return new is not None

            sites.append(move_number)
        elif isinstance(right, dict):

            def move_factor(c: Cond = c, cls: str = cls) -> bool:
                new = _step(rng, g.band_grid(cls), float(c["right"]["factor"]))
                c["right"]["factor"] = new
                return new is not None

            sites.append(move_factor)
    ex = d["exits"]
    for key in ("stop_loss_atr", "take_profit_atr", "max_bars"):
        if ex.get(key) is not None:

            def move_exit(key: str = key) -> bool:
                new = _step(rng, g.exits[key], float(ex[key]))
                if new is None:
                    return False
                ex[key] = int(new) if key == "max_bars" else new
                return True

            sites.append(move_exit)
    man = ex.get("management")
    if man is not None:
        for key in ("trailing_atr", "trailing_activation_atr", "breakeven_trigger_atr"):
            if man.get(key) or (key == "trailing_activation_atr" and man.get("trailing_atr")):

                def move_man(key: str = key) -> bool:
                    new = _step(rng, g.management[key], float(man[key]))
                    if new is None:
                        return False
                    man[key] = new
                    return True

                sites.append(move_man)
    if not sites:
        return None
    return d if rng.choice(sites)() else None


def _operand_swap(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    sites: list[tuple[Cond, str]] = []
    for _, _, _, c in _conditions(d):
        sites.append((c, "left"))
        if isinstance(c.get("right"), str):
            sites.append((c, "right"))
        elif isinstance(c.get("right"), dict):
            sites.append((c, "of"))
    if not sites:
        return None
    c, where = rng.choice(sites)
    holder = c["right"] if where == "of" else c
    key = "of" if where == "of" else where
    current = str(holder[key])
    cls = g.classes.get(current, "price")
    names = {str(c["left"])}
    right = c.get("right")
    names.add(str(right["of"]) if isinstance(right, dict) else str(right))
    options = [n for n in g.operands.get(cls, ()) if n not in names]
    if not options:
        return None
    holder[key] = rng.choice(options)
    return d


def _op_flip(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    sites = [c for _, _, _, c in _conditions(d) if c["op"] in gr.FLIP]
    if not sites:
        return None
    c = rng.choice(sites)
    c["op"] = gr.FLIP[str(c["op"])]
    return d


def _add_condition(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    entry = rng.choice(d["entries"])
    if len(entry["all"]) >= g.max_conditions:
        return None
    new = gr.random_condition(rng, g)
    if new is None:
        return None
    entry["all"].append(new if entry["side"] == "buy" else gr.mirror_condition(new, g))
    return d


def _remove_condition(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    entries = [e for e in d["entries"] if len(e["all"]) >= 2]
    if not entries:
        return None
    entry = rng.choice(entries)
    entry["all"].pop(rng.randrange(len(entry["all"])))
    return d


def _exit_style(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    current = gr.exit_style_of(d["exits"])
    style = rng.choice([s for s in gr.EXIT_STYLES if s != current])
    exits = gr.set_exit_style(rng, g, d["exits"], style, _sides(d), gr.exit_kind(str(d["family"])))
    if exits is None:
        return None
    d["exits"] = exits
    return d


def _management_toggle(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    ex = d["exits"]
    man = dict(ex.get("management") or gr.management_off())
    element = rng.choice(("trailing", "breakeven", "exit_when", "session_exit"))
    if element == "trailing":
        if man["trailing_atr"]:
            man["trailing_atr"], man["trailing_activation_atr"] = 0.0, 0.0
        else:
            lo, hi = gr.SAMPLE_RANGES["trailing_atr"]
            man["trailing_atr"] = gr.pick(rng, g.management["trailing_atr"], lo, hi)
    elif element == "breakeven":
        if man["breakeven_trigger_atr"]:
            man["breakeven_trigger_atr"], man["breakeven_offset_atr"] = 0.0, 0.0
        else:
            lo, hi = gr.SAMPLE_RANGES["breakeven_trigger_atr"]
            trigger = gr.pick(rng, g.management["breakeven_trigger_atr"], lo, hi)
            man["breakeven_trigger_atr"] = trigger
            man["breakeven_offset_atr"] = rng.choice(
                [v for v in g.management["breakeven_offset_atr"] if v < trigger]
            )
    elif element == "exit_when":
        if man["exit_when"]:
            man["exit_when"] = []
        else:
            rule = gr.exit_rule(rng, g, gr.exit_kind(str(d["family"])))
            if rule is None:
                return None
            man["exit_when"] = [{"side": s, "all": rule if s == "buy" else [gr.mirror_condition(c, g) for c in rule]}
                                for s in _sides(d)]  # fmt: skip
    else:
        if man["session_exit"]:
            man["session_exit"] = []
        elif g.session_exits:
            man["session_exit"] = [gr.pick_window(rng, g.session_exits)]
        else:
            return None
    ex["management"] = None if gr.is_off(man) else man
    return d


def _time_window(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    if not g.time_windows:
        return None
    if d.get("time_windows") and rng.random() < 0.5:
        d["time_windows"] = None
    else:
        d["time_windows"] = [gr.pick_window(rng, g.time_windows)]
    return d


def _mirror_rules(d: Body, g: Grammar, source: str, target: str) -> None:
    """The ``target`` side's entry (and exit_when rule) rebuilt as the mirror image of ``source``."""
    src = next(e for e in d["entries"] if e["side"] == source)
    image = {"side": target, "all": [gr.mirror_condition(c, g) for c in src["all"]]}
    d["entries"] = [e for e in d["entries"] if e["side"] != target] + [image]
    man = d["exits"].get("management")
    if man is not None and man.get("exit_when"):
        rules = {r["side"]: r for r in man["exit_when"]}
        rules.pop(target, None)
        if source in rules:
            rules[target] = {
                "side": target,
                "all": [gr.mirror_condition(c, g) for c in rules[source]["all"]],
            }
        man["exit_when"] = [rules[s] for s in sorted(rules)]


def _side_mirror(rng: random.Random, d: Body, g: Grammar) -> Body | None:
    sides = _sides(d)
    if len(sides) == 1:
        source = sides[0]
        _mirror_rules(d, g, source, "sell" if source == "buy" else "buy")
        return d
    if rng.random() < 0.2:  # one-sided (rarely): drop a side and its exit rule
        drop = rng.choice(sides)
        d["entries"] = [e for e in d["entries"] if e["side"] != drop]
        man = d["exits"].get("management")
        if man is not None and man.get("exit_when"):
            man["exit_when"] = [r for r in man["exit_when"] if r["side"] != drop]
            d["exits"]["management"] = None if gr.is_off(man) else man
        return d
    source = rng.choice(sides)
    _mirror_rules(d, g, source, "sell" if source == "buy" else "buy")
    return d


MUTATIONS: Final[dict[str, Callable[[random.Random, Body, Grammar], Body | None]]] = {
    "point": _point, "operand_swap": _operand_swap, "op_flip": _op_flip, "add_condition": _add_condition,
    "remove_condition": _remove_condition, "exit_style": _exit_style, "management_toggle": _management_toggle,
    "time_window": _time_window, "side_mirror": _side_mirror,
}  # fmt: skip


def _offspring(body: Body | None, g: Grammar, *parents: Mapping[str, Any]) -> dict[str, Any] | None:
    """The canonical offspring when it is valid and differs from every parent's rules; else None (never repaired)."""
    if body is None:
        return None
    out = gr.finish(body, g)
    if out is None or gr.validate(out, g):
        return None
    if any(out == gr.finish(dict(p), g) for p in parents):
        return None
    return out


def _parent(cand: Mapping[str, Any], g: Grammar) -> Body | None:
    """The canonical copy of a valid parent (None: an invalid parent is never varied)."""
    if gr.validate(cand, g):
        return None
    out = gr.finish(copy.deepcopy(dict(cand)), g)
    return None if out is None or gr.validate(out, g) else out


#: SF2-10 learning-guided mutation: every operator keeps a probability inside [MIN_SHARE / n, MAX_SHARE / n]
MIN_SHARE: Final = 0.5
MAX_SHARE: Final = 2.0
#: operators that keep the mechanism (parameter or operator tweaks); the others change its structure
PARAMETRIC: Final = ("point", "op_flip")


def bounded_weights(weights: Mapping[str, float]) -> dict[str, float]:
    """Normalized operator probabilities, each clamped into [MIN_SHARE / n, MAX_SHARE / n] (and renormalized), so no
    operator is ever switched off or allowed to dominate; an unknown operator or a bad weight is refused."""
    n = len(OPERATORS)
    if set(weights) - set(OPERATORS) or any(
        not isinstance(w, int | float) or isinstance(w, bool) or not w >= 0
        for w in weights.values()
    ):
        raise ValueError("operator weights: known operators with non-negative numbers only")
    raw = [float(weights.get(op, 1.0)) for op in OPERATORS]
    total = sum(raw)
    probs = [w / total for w in raw] if total > 0 else [1.0 / n] * n
    lo, hi = MIN_SHARE / n, MAX_SHARE / n
    fixed: dict[int, float] = {}
    for _ in range(
        n + 1
    ):  # water-filling: pin the violators at their bound, rescale the free ones (exact)
        free = [i for i in range(n) if i not in fixed]
        mass = 1.0 - sum(fixed.values())
        base = sum(probs[i] for i in free)
        scaled = {i: (probs[i] / base * mass if base > 0 else mass / len(free)) for i in free}
        low = [i for i, p in scaled.items() if p < lo - 1e-12]
        high = [i for i, p in scaled.items() if p > hi + 1e-12]
        if not low and not high:
            probs = [fixed.get(i, scaled.get(i, 0.0)) for i in range(n)]
            break
        for i in low:
            fixed[i] = lo
        for i in high:
            fixed[i] = hi
    return {op: round(p, 6) for op, p in zip(OPERATORS, probs, strict=True)}


def learned_weights(penalty: float) -> dict[str, float]:
    """The operator preference for a parent whose mechanism carries the mechanism-memory ``penalty`` (0 .. <1): the
    more its mechanism was already tried without success, the more structural operators are preferred over
    parameter tweaks. Bounded by ``bounded_weights``; penalty 0 is the uniform draw."""
    p = min(max(float(penalty), 0.0), 1.0)
    return bounded_weights({op: (1.0 - p) if op in PARAMETRIC else (1.0 + p) for op in OPERATORS})


def mutate_with_name(
    rng: random.Random,
    cand: Mapping[str, Any],
    g: Grammar,
    weights: Mapping[str, float] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """One mutation operator and its valid offspring (None: discarded). Without ``weights`` the operator is drawn
    uniformly from ``OPERATORS`` (the original draw); with them (``bounded_weights``) by those probabilities."""
    if weights is None:
        name = rng.choice(OPERATORS)
    else:
        probs = bounded_weights(weights)
        name = rng.choices(OPERATORS, weights=[probs[op] for op in OPERATORS])[0]
    parent = _parent(cand, g)
    if parent is None:
        return name, None
    body = MUTATIONS[name](rng, parent, g)
    return name, _offspring(body, g, cand)


def mutate(rng: random.Random, cand: Mapping[str, Any], g: Grammar) -> dict[str, Any] | None:
    return mutate_with_name(rng, cand, g)[1]


# --------------------------------------------------------------------------- crossover
def _uniform_block(rng: random.Random, a: Body, b: Body) -> Body | None:
    pa, pb = {e["side"]: e for e in a["entries"]}, {e["side"]: e for e in b["entries"]}
    entries = []
    for side in ("buy", "sell"):
        parent = pa if rng.random() < 0.5 else pb
        if side in parent:
            entries.append(copy.deepcopy(parent[side]))
    if not entries:
        return None
    child = copy.deepcopy(a)
    child["entries"] = entries
    for key in ("exits", "filters", "time_windows"):
        child[key] = copy.deepcopy((a if rng.random() < 0.5 else b).get(key))
    return child


def _one_point(rng: random.Random, a: Body, b: Body) -> Body | None:
    pa, pb = {e["side"]: e for e in a["entries"]}, {e["side"]: e for e in b["entries"]}
    shared = [s for s in ("buy", "sell") if s in pa and s in pb]
    if not shared:
        return None
    side = rng.choice(shared)
    ca, cb = pa[side]["all"], pb[side]["all"]
    i = rng.randint(1, len(ca))
    j = rng.randrange(len(cb))
    child = copy.deepcopy(a)
    for e in child["entries"]:
        if e["side"] == side:
            e["all"] = copy.deepcopy(ca[:i] + cb[j:])
    return child


def crossover_with_name(rng: random.Random, a: Mapping[str, Any], b: Mapping[str, Any],
                        g: Grammar) -> tuple[str, dict[str, Any] | None]:  # fmt: skip
    name = rng.choice(CROSSOVERS)
    fn = _uniform_block if name == "uniform_block" else _one_point
    pa, pb = _parent(a, g), _parent(b, g)
    if pa is None or pb is None:
        return name, None
    return name, _offspring(fn(rng, pa, pb), g, a, b)


def crossover(
    rng: random.Random, a: Mapping[str, Any], b: Mapping[str, Any], g: Grammar
) -> dict[str, Any] | None:
    """Uniform block crossover (per-side entries, exits, filters, time windows) or one-point crossover inside a shared
    side's condition list; the child keeps parent ``a``'s family. None when the child is invalid or equals a parent."""
    return crossover_with_name(rng, a, b, g)[1]


def immigrant(rng: random.Random, g: Grammar) -> dict[str, Any]:
    """A new random member (``grammar.sample``)."""
    return gr.sample(rng, g)
