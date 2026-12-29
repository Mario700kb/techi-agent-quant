"""Server message codes (v03.4.7, ``maq_api.messages``) and the dashboard's presentation mapping.

* ``dashboard/src/api/serverMessages.json`` is generated from ``messages.TEMPLATES`` (code -> English
  template); regenerate with ``UPDATE_DASHBOARD_FIXTURES=1``;
* every code is emitted somewhere in the API (no dead code the dashboard would translate);
* every English sentence/template the dashboard maps WITHOUT a code
  (``dashboard/src/lib/serverTextKnown.json``: stored events, artifact text, constant notices) is still
  emitted by the server code, so a wording change on the server cannot silently leave a stale entry.
"""

from __future__ import annotations

import ast
import json
import os
import re
import string
from functools import cache
from pathlib import Path

import pytest

from maq_api import messages

ROOT = Path(__file__).resolve().parents[3]
CODES_JSON = ROOT / "dashboard" / "src" / "api" / "serverMessages.json"
KNOWN_JSON = ROOT / "dashboard" / "src" / "lib" / "serverTextKnown.json"
#: where user-facing server text is written (API, safety rules, gateway)
SOURCES = [*sorted((ROOT / "packages").glob("*/src")), ROOT / "services" / "mt5-gateway"]
#: reviewed text shipped as data: shown with a recommendation
REGISTER = ROOT / "packages/maq-api/src/maq_api/assistant/improvement_register.json"
HOLE = "\x00"
_FORMAT_FIELD = re.compile(r"\{[A-Za-z_][^{}]*\}|%(?:\.\d+)?[sdf]")


def _placeholders(template: str) -> list[str]:
    return [name for _, name, _, _ in string.Formatter().parse(template) if name]


def _skeleton(node: ast.AST) -> str | None:
    """A string expression with every interpolated part replaced by HOLE (None: not a string)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return _FORMAT_FIELD.sub(HOLE, node.value)
    if isinstance(node, ast.JoinedStr):
        return "".join(
            v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else HOLE
            for v in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _skeleton(node.left), _skeleton(node.right)
        if left is None and right is None:
            return None
        return (left if left is not None else HOLE) + (right if right is not None else HOLE)
    return None


def _register_texts(value: object) -> set[str]:
    if isinstance(value, str):
        return {value} if " " in value else set()
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return {text for item in items for text in _register_texts(item)}


@cache
def _corpus() -> tuple[str, ...]:
    out: set[str] = set()
    for base in SOURCES:
        for path in base.rglob("*.py"):
            if "tests" in path.parts or path.name == "messages.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                text = _skeleton(node)
                if text and len(text) > 1:
                    out.add(text)
    out |= _register_texts(json.loads(REGISTER.read_text(encoding="utf-8"))["records"])
    return tuple(sorted(out))


def _emitted(template: str) -> bool:
    fragments = re.split(r"\{\w+\}", template)
    pattern = re.compile("(?s)" + ".*?".join(re.escape(f) for f in fragments))
    corpus = _corpus()
    if any(pattern.fullmatch(entry) for entry in corpus):
        return True
    # a sentence assembled from several literals ("a: " + ("b" if x else "c")): each piece between
    # placeholders must be the end of one literal, whole literals, and the start of another (<= 3)
    pieces = [f for f in fragments if f.strip()]
    return any(len(p) >= 8 for p in pieces) and all(_covered(p) for p in pieces)


@cache
def _parts() -> tuple[frozenset[str], tuple[str, ...]]:
    """Every literal piece of the server code (an f-string is split at its placeholders)."""
    parts = {p for entry in _corpus() for p in entry.split(HOLE) if p}
    return frozenset(parts), tuple(sorted(parts))


def _covered(piece: str) -> bool:
    exact, parts = _parts()
    if any(piece in p for p in parts):
        return True

    def ends(s: str) -> bool:
        return any(p.endswith(s) for p in parts)

    def starts(s: str) -> bool:
        return any(p.startswith(s) for p in parts)

    n = len(piece)
    for i in range(1, n):
        head, tail = piece[:i], piece[i:]
        if not ends(head):
            continue
        if starts(tail):
            return True
        if any(piece[i:j] in exact and starts(piece[j:]) for j in range(i + 1, n)):
            return True
    return False


def test_the_dashboard_code_table_is_generated_from_the_templates() -> None:
    table = dict(sorted(messages.TEMPLATES.items()))
    if os.environ.get("UPDATE_DASHBOARD_FIXTURES") == "1":
        CODES_JSON.write_text(json.dumps(table, indent=2, ensure_ascii=False) + "\n", "utf-8")
    assert json.loads(CODES_JSON.read_text(encoding="utf-8")) == table, (
        "dashboard/src/api/serverMessages.json is stale: run with UPDATE_DASHBOARD_FIXTURES=1"
    )


@pytest.mark.parametrize("code", sorted(messages.TEMPLATES))
def test_every_template_is_well_formed(code: str) -> None:
    template = messages.TEMPLATES[code]
    names = _placeholders(template)
    assert len(names) == len(set(names)), "a placeholder appears twice"
    assert all(re.fullmatch(r"[a-z][a-z_]*", n) for n in names)
    static = re.sub(r"\{\w+\}", "", template)
    assert len(re.findall(r"[A-Za-z]", static)) >= 2, "a template must carry words of its own"


def test_every_code_is_emitted_by_the_api() -> None:
    used: set[str] = set()
    for path in (ROOT / "packages" / "maq-api" / "src").rglob("*.py"):
        if path.name == "messages.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                used.add(node.value)
    assert sorted(set(messages.TEMPLATES) - used) == []


def test_ref_and_render_agree_and_refuse_wrong_parameters() -> None:
    text, ref = messages.coded("router.account_demo", server="Test-Demo")
    assert text == "DEMO on Test-Demo"
    assert ref == {"code": "router.account_demo", "params": {"server": "Test-Demo"}}
    nested = messages.ref(
        "router.account_unconfirmed",
        reason=messages.ref("gateway.not_connected", connection="disconnected"),
        server="Test-Demo",
    )
    assert messages.render(nested) == (
        "the gateway is not connected (disconnected): the active account record says Test-Demo, "
        "not confirmed by the terminal"
    )
    with pytest.raises(ValueError, match="do not match"):
        messages.ref("router.account_demo")
    with pytest.raises(KeyError):
        messages.ref("router.no_such_code")


def test_every_presentation_mapped_text_is_still_emitted_by_the_server() -> None:
    """The dashboard maps these English texts (no code: stored rows, artifacts, constants) to
    Albanian by exact sentence or anchored template. Each must still exist in the server code."""
    known = json.loads(KNOWN_JSON.read_text(encoding="utf-8"))
    assert isinstance(known, list) and known
    assert len(known) == len(set(known)), "duplicate entries"
    stale = [t for t in known if not _emitted(t)]
    assert stale == []
    for template in known:
        names = _placeholders(template)
        assert len(names) == len(set(names)), template
        if names:  # an anchored template needs words of its own around the placeholders
            assert len(re.findall(r"[A-Za-z]", re.sub(r"\{\w+\}", "", template))) >= 5, template
            assert not re.search(r"\}\{", template), f"adjacent placeholders: {template}"


def test_the_drift_check_catches_a_changed_wording() -> None:
    assert (
        _emitted("no active DEMO account and no terminal account is known") is False
    )  # coded only
    assert _emitted("MAQ_GATEWAY_URL / MAQ_GATEWAY_TOKEN not set")
    assert _emitted("ingested {n} cycle file(s)")
    assert not _emitted("ingested {n} cycle files, all of them")
