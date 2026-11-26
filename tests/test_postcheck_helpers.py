"""tools/release/postcheck_helpers: post-deployment checks accept a growing append-only history (v03.5)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.release import postcheck_helpers as ph

NQ = "NO QUALIFIED CANDIDATES"
HARD_CODED = f'assert labels == ["{NQ}", "{NQ}"], labels'
# optional, read only: the deployed update script of a package (work/v03411/techi-api-update.sh)
DEPLOYED = Path(os.environ.get("TECHI_DEPLOYED_UPDATE_SCRIPT", "/nonexistent/techi-api-update.sh"))


def _run(line: str, labels: list[str]) -> bool:
    try:
        exec(line, {}, {"labels": labels})  # noqa: S102 - the rendered one-line check under test
    except AssertionError:
        return False
    return True


def test_the_hard_coded_check_breaks_on_the_first_later_campaign() -> None:
    assert _run(HARD_CODED, [NQ, NQ])
    assert not _run(
        HARD_CODED, [NQ, NQ, NQ]
    )  # campaign-3 recorded: every later update script died here


@pytest.mark.parametrize(
    ("labels", "ok"),
    [
        ([NQ, NQ], True),
        ([NQ, NQ, NQ], True),
        ([NQ, NQ, "QUALIFIED CANDIDATES", NQ], True),
        ([NQ], False),  # shrank
        ([], False),
        (["QUALIFIED CANDIDATES", NQ], False),  # the recorded prefix changed
        ([NQ, NQ, "SOMETHING ELSE"], False),  # an unknown label
    ],
)
def test_the_history_check_accepts_n_or_more_and_keeps_the_prefix(
    labels: list[str], ok: bool
) -> None:
    line = ph.render_history_assertion("labels", [NQ, NQ])
    assert _run(line, labels) is ok
    if ok:
        ph.check_history(labels, [NQ, NQ], allowed=ph.RESULT_LABELS, what="results")
    else:
        with pytest.raises(ph.PostcheckError):
            ph.check_history(labels, [NQ, NQ], allowed=ph.RESULT_LABELS, what="results")


def test_the_rendered_line_runs_inside_a_single_quoted_shell_program() -> None:
    line = ph.render_history_assertion("labels", [NQ, NQ])
    assert "'" not in line and "\\" not in line and "\n" not in line
    program = f'labels = ["{NQ}", "{NQ}", "{NQ}"]\n{line}\nprint("ok")'
    out = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, check=False
    )
    assert out.returncode == 0 and out.stdout.strip() == "ok"
    with pytest.raises(ValueError):
        ph.render_history_assertion("labels", ["it's"])
    with pytest.raises(ValueError):
        ph.render_history_assertion("not a name", [NQ])


def test_counts_are_at_least_never_exactly() -> None:
    assert ph.check_at_least(56, 49, "trials") == 56
    with pytest.raises(ph.PostcheckError):
        ph.check_at_least(48, 49, "trials")
    assert _run(
        ph.render_at_least_assertion("labels", 2).replace("labels >=", "len(labels) >="),
        [NQ, NQ, NQ],
    )
    assert ph.render_at_least_assertion("rows", 49) == "assert rows >= 49, rows"


def test_the_substitution_is_exact_and_the_label_query_is_ordered() -> None:
    assert ph.substitute(f"a\n{HARD_CODED}\nb", HARD_CODED, "x") == "a\nx\nb"
    with pytest.raises(ph.PostcheckError):
        ph.substitute("nothing here", HARD_CODED, "x")
    with pytest.raises(ph.PostcheckError):
        ph.substitute(f"{HARD_CODED}\n{HARD_CODED}", HARD_CODED, "x")
    assert ph.RESULT_LABELS_SQL.endswith("order by id")


@pytest.mark.skipif(
    not DEPLOYED.is_file(), reason="set TECHI_DEPLOYED_UPDATE_SCRIPT to a deployed update script"
)
def test_the_deployed_script_has_the_anchor_once_and_is_never_written() -> None:
    before = DEPLOYED.read_bytes()
    text = before.decode()
    patched = ph.substitute(text, HARD_CODED, ph.render_history_assertion("labels", [NQ, NQ]))
    assert HARD_CODED not in patched and "labels[:2] ==" in patched
    assert DEPLOYED.read_bytes() == before  # read only: deployed packages are never modified
