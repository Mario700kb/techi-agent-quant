"""IRE-3: the reviewed EX5 allow-list ``techi-ex5-allowlist/1`` (``config/research/ex5_allowlist.json``).

Each entry names an EX5 by sha256, its role and its provenance (source revision or tree, MetaEditor build and binary,
lab image, evidence). Research packages (IRE-4) accept role ``research`` only: an execution EX5 never enters a
research package. Entries change only by a reviewed commit; ``research_engine.ea_build`` prints a candidate entry.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

FORMAT: Final = "techi-ex5-allowlist/1"
Role = Literal["research", "execution_reference"]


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


class Allowlist(_Closed):
    format: Literal["techi-ex5-allowlist/1"]
    note: str
    entries: list[Entry]


def load(path: Path) -> Allowlist:
    allowlist = Allowlist.model_validate(json.loads(path.read_bytes()))
    hashes = [entry.ex5_sha256 for entry in allowlist.entries]
    if len(hashes) != len(set(hashes)):
        raise ValueError("an EX5 is listed twice")
    return allowlist


def hashes(path: Path, *, role: Role = "research") -> frozenset[str]:
    return frozenset(entry.ex5_sha256 for entry in load(path).entries if entry.role == role)
