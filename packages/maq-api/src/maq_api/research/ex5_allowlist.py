"""IRE-3: the reviewed EX5 allow-list ``techi-ex5-allowlist/1`` (``config/research/ex5_allowlist.json``).

Each entry names an EX5 by sha256, its role and its provenance (source revision or tree, MetaEditor build and binary,
lab image, evidence). Research packages (IRE-4) accept role ``research`` only: an execution EX5 never enters a
research package. Entries change only by a reviewed commit; ``research_engine.ea_build`` prints a candidate entry.

H8: role ``research_executor`` is a research EX5 that executes registered techi-strategy specifications (the native
interpreter ``TechiSpecResearchEA``). Before its EX5 exists it is listed under ``pending`` (``PendingEntry``): the
source identity only, ``ex5_sha256`` null, status ``pending_windows_acceptance``. A pending entry is never returned by
``hashes`` / ``research_package_hashes``, so no package, seal or import can use it; acceptance is a reviewed change
that moves it to ``entries`` with the sha256 of the compiled EX5 (and removes it from ``pending``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

FORMAT: Final = "techi-ex5-allowlist/1"
Role = Literal["research", "execution_reference", "research_executor"]
#: the roles a research package (IRE-4) may carry; an execution EX5 never enters one
RESEARCH_PACKAGE_ROLES: Final = ("research", "research_executor")


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Compiler(_Closed):
    metaeditor_build: int = Field(ge=1)
    metaeditor_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    image: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")


class Entry(_Closed):
    ex5_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(pattern=r"^[A-Za-z0-9_]{1,64}\.ex5$")
    role: Role
    source_rev: str = Field(min_length=3, max_length=128)
    source_tree: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    compiler: Compiler
    recorded: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    evidence: str = Field(min_length=10, max_length=600)
    rebuild_verified: bool


class PendingEntry(_Closed):
    """A research executor whose EX5 is not compiled / accepted yet: never usable for evidence."""

    name: str = Field(pattern=r"^[A-Za-z0-9_]{1,64}\.ex5$")
    role: Literal["research_executor"]
    status: Literal["pending_windows_acceptance"]
    ex5_sha256: None = None
    interpreter: str = Field(min_length=3, max_length=64)
    expert_path: str = Field(pattern=r"^[A-Za-z0-9_]{1,32}\\[A-Za-z0-9_]{1,64}\.ex5$")
    entry: str = Field(min_length=3, max_length=128)
    source_tree: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_files: dict[str, str] = Field(min_length=1, max_length=64)
    source_rev: str = Field(min_length=3, max_length=128)
    recorded: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    evidence: str = Field(min_length=10, max_length=600)


class Allowlist(_Closed):
    format: Literal["techi-ex5-allowlist/1"]
    note: str
    entries: list[Entry]
    pending: list[PendingEntry] = Field(default_factory=list)


def load(path: Path) -> Allowlist:
    allowlist = Allowlist.model_validate(json.loads(path.read_bytes()))
    hashes = [entry.ex5_sha256 for entry in allowlist.entries]
    if len(hashes) != len(set(hashes)):
        raise ValueError("an EX5 is listed twice")
    accepted = {entry.name for entry in allowlist.entries}
    pending = [entry.name for entry in allowlist.pending]
    if len(pending) != len(set(pending)) or accepted & set(pending):
        raise ValueError("a pending executor is listed twice or is already accepted")
    return allowlist


def hashes(path: Path, *, role: Role = "research") -> frozenset[str]:
    return frozenset(entry.ex5_sha256 for entry in load(path).entries if entry.role == role)


def research_package_hashes(path: Path) -> frozenset[str]:
    """The accepted EX5s a research package may carry (roles ``RESEARCH_PACKAGE_ROLES``; pending entries never)."""
    return frozenset(e.ex5_sha256 for e in load(path).entries if e.role in RESEARCH_PACKAGE_ROLES)


def executor_state(path: Path, name: str) -> dict[str, str | None]:
    """``accepted`` (with its EX5 sha256), ``pending_windows_acceptance`` or ``unknown`` for an executor EX5 name."""
    allowlist = load(path)
    for entry in allowlist.entries:
        if entry.name == name and entry.role == "research_executor":
            return {"state": "accepted", "ex5_sha256": entry.ex5_sha256}
    for pending in allowlist.pending:
        if pending.name == name:
            return {"state": pending.status, "ex5_sha256": None}
    return {"state": "unknown", "ex5_sha256": None}
