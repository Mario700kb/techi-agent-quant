"""The TECHI EA file bridge (work/specs/TECHI_EA_PROTOCOL_V1.md §1, §7, §8).

The gateway runs in the same Wine prefix as the terminal, so it reaches the EA through files in the
terminal data dir (``MQL5/Files/techi``): no network path, no WebRequest, and no order.

* **Writes** (admin token): a manifest, command or AI-context **body** from the api is validated
  (``maq_core.ea_protocol``), gets the next ``seq`` of its stream (manifests and commands share one
  per portfolio; contexts have one per symbol), ``issued_at``, ``digest`` and ``hmac``, and is written
  atomically (``<name>.tmp.<random>``, flush, fsync, rename). The ``seq`` is persisted in the state
  dir BEFORE the file is written, so a crash can skip a number but never reuse one.
* **Key.** The HMAC key comes only from ``MAQ_EA_HMAC_KEY_FILE`` (hex text, >= 32 bytes). Without a
  valid key every write answers 503 ``ea_key_unavailable`` (fail closed); the key is never logged,
  returned or stored anywhere but in memory (the supervisor copies the file to ``techi/ea.key``).
* **Reads** (read token): the EA's ``status/<portfolio>.json`` and ``ledger/<portfolio>.jsonl``, with
  size limits; a file that does not parse fully is reported, never half-used; a ledger's last line
  without its newline is an append in progress and is skipped.
* **Restore (D-DUR-1, ``techi-ea-command/2``).** ``restore_prev_state`` is accepted only as /2 with a well-formed
  ``prev_sha256`` (``maq_core.ea_protocol``); never for a portfolio whose current manifest is ``demo`` while
  ``BROKER_WRITES_LOCKED`` holds (and never without a readable manifest: fail closed); its ``command_id`` is
  persisted in the state dir BEFORE the file is written, so the same command is never signed twice. The EA's
  result is always PAUSED. Every other command stays ``techi-ea-command/1``, unchanged.
* **Names.** A portfolio id must match ``^[a-z0-9][a-z0-9-]{2,47}$`` and a symbol
  ``^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$``; every resolved path must stay inside the files dir.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from maq_core import ea_protocol as protocol
from maq_core import safety
from maq_core.ea_protocol import ProtocolError

log = logging.getLogger("maq_mt5_gateway.ea")

KEY_ENV = "MAQ_EA_HMAC_KEY"
LEDGER_READ_LIMIT = 16 * 1024 * 1024
LEDGER_PAGE = 500


class EaUnavailable(Exception):
    """The bridge cannot write (no key, no files dir): HTTP 503, nothing is written."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


@dataclass
class EaBridge:
    files_dir: Path | None
    state_dir: Path | None
    _key: bytes | None = field(default=None, repr=False)
    key_state: str = "missing"  # missing | invalid | configured
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def __repr__(self) -> str:  # never print the key
        return f"EaBridge(files_dir={self.files_dir!r}, key_state={self.key_state!r})"

    # ------------------------------------------------------------------ set-up
    @classmethod
    def from_settings(cls, files_dir: str | None, state_dir: str | None,
                      env: dict[str, str] | None = None) -> EaBridge:  # fmt: skip
        """Read the key file named by ``MAQ_EA_HMAC_KEY_FILE`` (never the variable itself)."""
        from maq_mt5_gateway.secret_files import SecretError, read_secret_file

        env = dict(os.environ) if env is None else env
        bridge = cls(Path(files_dir) if files_dir else None, Path(state_dir) if state_dir else None)
        path = env.get(f"{KEY_ENV}_FILE", "")
        if env.get(KEY_ENV):
            log.warning("ea: %s from the environment is ignored; use %s_FILE", KEY_ENV, KEY_ENV)
        if not path:
            return bridge
        try:
            bridge.set_key(read_secret_file(path, KEY_ENV))
        except (SecretError, ProtocolError) as error:
            bridge.key_state = "invalid"
            log.warning("ea: the HMAC key is unusable (%s); EA writes are refused", error)
        return bridge

    def set_key(self, text: str) -> None:
        self._key = protocol.parse_key(text)
        self.key_state = "configured"

    def view(self) -> dict[str, Any]:
        return {
            "files_dir_configured": self.files_dir is not None,
            "state_dir_configured": self.state_dir is not None,
            "key": self.key_state,
            "writes": "available" if self._writable() is None else "refused",
            "refusal": self._writable(),
        }

    def _writable(self) -> str | None:
        if self.files_dir is None:
            return "no EA files dir is configured (--ea-files-dir)"
        if self.state_dir is None:
            return "no EA state dir is configured (--ea-state-dir)"
        if self._key is None:
            return ("the EA HMAC key is not configured (MAQ_EA_HMAC_KEY_FILE)" if self.key_state ==
                    "missing" else "the EA HMAC key file is invalid")  # fmt: skip
        return None

    # ------------------------------------------------------------------ paths
    def _path(self, folder: str, name: str, suffix: str) -> Path:
        assert self.files_dir is not None
        root = self.files_dir.resolve()
        target = (root / folder / f"{name}{suffix}").resolve()
        if target.parent != (root / folder).resolve():  # defence in depth after the regex
            raise ProtocolError("bad_name", "the name leaves the EA files dir")
        return target

    # ------------------------------------------------------------------ sequence
    def _seq_file(self) -> Path:
        assert self.state_dir is not None
        return self.state_dir / "ea_seq.json"

    def _read_seqs(self) -> dict[str, int]:
        try:
            data = json.loads(self._seq_file().read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:  # never restart a stream at 1 silently
            raise EaUnavailable("ea_state_unreadable",
                                f"the EA sequence state cannot be read ({type(error).__name__})") from None  # fmt: skip
        if not isinstance(data, dict) or not all(isinstance(v, int) for v in data.values()):
            raise EaUnavailable("ea_state_unreadable", "the EA sequence state is malformed")
        return {str(k): int(v) for k, v in data.items()}

    def _on_disk_seq(self, *paths: Path) -> int:
        """The highest seq already in the files (a lost state file must not rewind a stream)."""
        best = 0
        for path in paths:
            with contextlib.suppress(OSError, ProtocolError, ValueError):
                if path.stat().st_size <= protocol.MAX_CONTROL_BYTES:
                    seq = protocol.strict_loads(path.read_bytes()).get("seq")
                    if isinstance(seq, int) and not isinstance(seq, bool):
                        best = max(best, seq)
        return best

    def _restore_file(self) -> Path:
        assert self.state_dir is not None
        return self.state_dir / "ea_restores.json"

    def _claim_restore(self, command_id: str) -> None:
        """Persist a restore's ``command_id`` before its file is written; a repeated id is a replay."""
        path = self._restore_file()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = []
        except (OSError, ValueError) as error:  # never forget the used ids silently
            raise EaUnavailable("ea_state_unreadable",
                                f"the EA restore state cannot be read ({type(error).__name__})") from None  # fmt: skip
        if not isinstance(data, list) or not all(isinstance(v, str) for v in data):
            raise EaUnavailable("ea_state_unreadable", "the EA restore state is malformed")
        if command_id in data:
            raise ProtocolError("replayed", "this restore command was already signed")
        assert self.state_dir is not None
        self.state_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, json.dumps([*data, command_id]).encode("utf-8"))

    def _restore_guard(self, name: str) -> None:
        """A restore needs the portfolio's current manifest, and never a demo one while the locks hold."""
        path = self._path("manifests", name, ".json")
        try:
            if path.stat().st_size > protocol.MAX_CONTROL_BYTES:
                raise ProtocolError("restore_no_manifest", "the portfolio's manifest is too large")
            current = protocol.strict_loads(path.read_bytes())
        except FileNotFoundError:
            raise ProtocolError(
                "restore_no_manifest", "no manifest was written for this portfolio"
            ) from None
        except (OSError, ProtocolError):
            raise ProtocolError(
                "restore_no_manifest", "the portfolio's manifest cannot be read"
            ) from None
        mode = current.get("mode") if isinstance(current, dict) else None
        if mode not in protocol.MODES:
            raise ProtocolError(
                "restore_no_manifest", "the portfolio's manifest names no valid mode"
            )
        if mode == "demo" and safety.BROKER_WRITES_LOCKED:  # read at call time
            raise ProtocolError("demo_locked", "demo is refused while BROKER_WRITES_LOCKED")

    def _next_seq(self, stream: str, *files: Path) -> int:
        seqs = self._read_seqs()
        seq = max(seqs.get(stream, 0), self._on_disk_seq(*files)) + 1
        seqs[stream] = seq
        assert self.state_dir is not None
        self.state_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(self._seq_file(), json.dumps(seqs, sort_keys=True).encode("utf-8"))
        return seq

    # ------------------------------------------------------------------ writes
    async def write(self, kind: str, body: Any, now: datetime | None = None) -> dict[str, Any]:
        """Validate, number, sign and write one body. ``kind``: manifest | command | context."""
        now = now or datetime.now(UTC)
        if kind == "manifest":
            checked = protocol.validate_manifest_body(body, now=now)
            if checked["mode"] == "demo" and safety.BROKER_WRITES_LOCKED:  # read at call time
                raise ProtocolError("demo_locked", "demo is refused while BROKER_WRITES_LOCKED")
            name, folder = checked["portfolio_id"], "manifests"
        elif kind == "command":
            checked = protocol.validate_command_body(
                body
            )  # restore_prev_state only as techi-ea-command/2
            name, folder = checked["portfolio_id"], "commands"
        elif kind == "context":
            checked = protocol.validate_context_body(body)
            if protocol.parse_stamp(checked["expires_at"], "expires_at") <= now:
                raise ProtocolError("expired", "the AI context has already expired")
            name, folder = checked["symbol"], "context"
        else:  # pragma: no cover - routes pass a fixed kind
            raise ValueError(kind)
        problem = self._writable()
        if problem is not None:
            raise EaUnavailable("ea_key_unavailable" if self._key is None else "ea_not_configured",
                                problem)  # fmt: skip
        assert self._key is not None
        restore = kind == "command" and checked["action"] in protocol.ACTIONS_V2
        async with self._lock:  # one writer per process: numbers are handed out in order
            target = self._path(folder, name, ".json")
            if restore:  # checked under the lock, before a number is handed out
                await asyncio.to_thread(self._restore_guard, name)
                await asyncio.to_thread(self._claim_restore, checked["command_id"])
            others: tuple[Path, ...]
            if kind == "context":
                stream, others = f"context:{name}", (target,)
            else:  # manifests and commands share the portfolio's stream (spec §4)
                stream = f"portfolio:{name}"
                others = (
                    self._path("manifests", name, ".json"),
                    self._path("commands", name, ".json"),
                )
            seq = await asyncio.to_thread(self._next_seq, stream, *others)
            signed = protocol.sign(
                {**checked, "seq": seq, "issued_at": protocol.stamp(now)}, self._key
            )
            data = protocol.canonical_bytes(signed)
            if len(data) > protocol.MAX_CONTROL_BYTES:
                raise ProtocolError("too_large", "the signed file exceeds 256 KiB")
            await asyncio.to_thread(_atomic_write, target, data)
        log.info("ea: wrote %s %s seq %d digest %s", kind, name, seq, signed["digest"][:12])
        return {"kind": kind, "name": name, "seq": seq, "digest": signed["digest"],
                "issued_at": signed["issued_at"], "path": f"{folder}/{target.name}",
                **({"manifest_id": signed["manifest_id"], "portfolio_id": name,
                    "valid_until": signed["valid_until"]} if kind == "manifest" else {}),
                **({"command_id": signed["command_id"], "portfolio_id": name,
                    "action": signed["action"]} if kind == "command" else {}),
                **({"format": signed["format"], "prev_sha256": signed["prev_sha256"],
                    "effect": protocol.RESTORE_EFFECT} if restore else {}),
                **({"context_id": signed["context_id"], "symbol": name,
                    "expires_at": signed["expires_at"]} if kind == "context" else {})}  # fmt: skip

    # ------------------------------------------------------------------ reads
    def _summary(self, path: Path) -> dict[str, Any] | None:
        """What the gateway last wrote for a portfolio (seq, digest, ids), from the file itself."""
        try:
            if path.stat().st_size > protocol.MAX_CONTROL_BYTES:
                return {"error": "too_large"}
            data = protocol.strict_loads(path.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ProtocolError):
            return {"error": "unreadable"}
        if not isinstance(data, dict):
            return {"error": "unreadable"}
        # prev_sha256: only a techi-ea-command/2 restore has it (a v1 summary keeps its shape)
        keep = ("seq", "digest", "issued_at", "manifest_id", "mode", "trading_mode", "valid_from",
                "valid_until", "config_version", "command_id", "action", "assignment_id",
                "prev_sha256")  # fmt: skip
        return {k: data[k] for k in keep if k in data}

    def status(self) -> dict[str, Any]:
        """Every portfolio the EA or the gateway knows: telemetry plus the last control files."""
        if self.files_dir is None:
            return {"configured": False, "portfolios": []}
        names: set[str] = set()
        for folder, suffix in (("status", ".json"), ("manifests", ".json"), ("commands", ".json")):
            directory = self.files_dir / folder
            with contextlib.suppress(OSError):
                for entry in directory.iterdir():
                    stem = entry.name[: -len(suffix)] if entry.name.endswith(suffix) else None
                    if stem and ".tmp." not in entry.name and protocol.PORTFOLIO_ID.match(stem):
                        names.add(stem)
        out = []
        for name in sorted(names):
            out.append({"portfolio_id": name, **self._status_file(name),
                        "manifest": self._summary(self._path("manifests", name, ".json")),
                        "command": self._summary(self._path("commands", name, ".json"))})  # fmt: skip
        return {"configured": True, "portfolios": out}

    def _status_file(self, name: str) -> dict[str, Any]:
        path = self._path("status", name, ".json")
        try:
            info = path.stat()
            if info.st_size > protocol.MAX_STATUS_BYTES:
                return {"status": None, "status_error": "too_large"}
            data = protocol.strict_loads(path.read_bytes())
            protocol.validate_status(data, name)
        except FileNotFoundError:
            return {"status": None, "status_error": "missing"}
        except OSError:
            return {"status": None, "status_error": "unreadable"}
        except ProtocolError as error:  # also a file caught mid-write by a non-atomic writer
            return {"status": None, "status_error": error.code}
        modified = datetime.fromtimestamp(info.st_mtime, UTC)
        return {"status": data, "status_error": None, "file_modified_at": protocol.stamp(modified)}

    def ledger(self, portfolio_id: str, after_seq: int, limit: int = LEDGER_PAGE) -> dict[str, Any]:
        name = protocol.check_portfolio_id(portfolio_id)
        if self.files_dir is None:
            return {"configured": False, "portfolio_id": name, "trades": []}
        path = self._path("ledger", name, ".jsonl")
        try:
            size = path.stat().st_size
            with path.open("rb") as handle:
                data = handle.read(LEDGER_READ_LIMIT + 1)
        except FileNotFoundError:
            return {"configured": True, "portfolio_id": name, "trades": [], "exists": False,
                    "invalid_lines": [], "partial_tail": False, "truncated": False}  # fmt: skip
        truncated = len(data) > LEDGER_READ_LIMIT or size > LEDGER_READ_LIMIT
        data = data[:LEDGER_READ_LIMIT]
        lines = data.split(b"\n")
        partial = lines[-1] != b""  # an append in progress (or a cut at the read limit)
        complete = lines[:-1]
        trades: list[dict[str, Any]] = []
        invalid: list[dict[str, Any]] = []
        last_seq = 0
        for number, raw in enumerate(complete, start=1):
            if not raw.strip():
                continue
            try:
                if len(raw) > protocol.MAX_LEDGER_LINE_BYTES:
                    raise ProtocolError("too_large", "line too long")
                trade = protocol.validate_ledger_line(protocol.strict_loads(raw))
            except ProtocolError as error:
                invalid.append({"line": number, "error": error.code})
                continue
            if trade["trade_seq"] <= last_seq:
                invalid.append({"line": number, "error": "seq_not_increasing"})
                continue
            last_seq = trade["trade_seq"]
            if trade["trade_seq"] > after_seq and len(trades) < limit:
                trades.append(trade)
        return {"configured": True, "portfolio_id": name, "exists": True, "trades": trades,
                "last_trade_seq": last_seq, "invalid_lines": invalid[:50],
                "partial_tail": partial, "truncated": truncated,
                "more": len(trades) >= limit}  # fmt: skip


def _atomic_write(target: Path, data: bytes) -> None:
    """``<name>.tmp.<random>``, flush + fsync, rename onto ``<name>`` (readers ignore ``*.tmp.*``)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.name}.tmp.{secrets.token_hex(6)}")
    try:
        with temp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            temp.unlink()
        raise
