"""Credential store crypto core (Phase 3.2a / M4) and KEK rotation over rows (M5).

T-KEK-01 (fail closed), T-KEK-02 (init refuses), T-KEK-03 (rotation in one transaction),
T-KEK-04 (recovery round-trip), T-KEK-05 (no key material in rows, logs or output).
Synthetic keys and values only.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from maq_api import cli
from maq_api.db.models import Credential, Operator
from maq_api.db.session import Database
from maq_api.security import recovery, rotation, secrets_cli
from maq_api.security.envelope import CredentialError, SealedSecret, SecretStore, aad
from maq_api.security.kek import (
    KEK_BYTES,
    KekUnavailable,
    kek_status,
    load_keyring,
    parse_version,
    write_new_key,
)
from maq_api.settings import ApiSettings

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


def make_kek(
    directory: Path, name: str = "kek_v1", data: bytes | None = None, mode: int = 0o600
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(os.urandom(KEK_BYTES) if data is None else data)
    path.chmod(mode)
    return path


class TestKekProvider:
    def test_loads_a_valid_key(self, tmp_path: Path) -> None:
        ring = load_keyring(make_kek(tmp_path))
        assert ring.current_version == 1 and len(ring.current) == KEK_BYTES
        assert "keys" not in repr(ring) or "bytearray" not in repr(ring)
        ring.close()
        assert ring.keys == {}

    @pytest.mark.parametrize(
        ("setup", "reason"),
        [("missing", "missing"), ("short", "wrong_size"), ("long", "wrong_size"),
         ("dir", "not_regular_file"), ("badname", "bad_name"), ("symlink", "symlink")],
    )  # fmt: skip
    def test_fails_closed(self, tmp_path: Path, setup: str, reason: str) -> None:
        if setup == "missing":
            path = tmp_path / "kek_v1"
        elif setup == "short":
            path = make_kek(tmp_path, data=b"x" * 31)
        elif setup == "long":
            path = make_kek(tmp_path, data=b"x" * 33)
        elif setup == "dir":
            path = tmp_path / "kek_v1"
            path.mkdir()
        elif setup == "badname":
            path = make_kek(tmp_path, name="kek")
        else:
            target = make_kek(tmp_path / "real")
            path = tmp_path / "kek_v1"
            path.symlink_to(target)
        with pytest.raises(KekUnavailable) as raised:
            load_keyring(path)
        assert raised.value.reason.startswith(reason)

    @posix_only
    @pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644, 0o666])
    def test_group_or_world_access_is_refused(self, tmp_path: Path, mode: int) -> None:
        with pytest.raises(KekUnavailable, match="permissions"):
            load_keyring(make_kek(tmp_path, mode=mode))

    def test_unconfigured_is_unavailable(self) -> None:
        with pytest.raises(KekUnavailable, match="not_configured"):
            load_keyring(None)

    def test_windows_skips_the_mode_check_with_a_warning(self, tmp_path: Path) -> None:
        ring = load_keyring(make_kek(tmp_path, mode=0o644), windows=True)
        assert any("Windows" in w for w in ring.warnings)
        ring.close()

    def test_older_versions_are_loaded_for_decryption(self, tmp_path: Path) -> None:
        make_kek(tmp_path, "kek_v1")
        make_kek(tmp_path, "kek_v2")
        make_kek(tmp_path, "other_v1")  # another series is ignored
        make_kek(tmp_path, "kek_v3", mode=0o644)  # newer than current: never loaded
        ring = load_keyring(tmp_path / "kek_v2")
        assert ring.current_version == 2 and ring.versions == (1, 2)
        ring.close()

    def test_status_reports_no_key_material(self, settings: ApiSettings, tmp_path: Path) -> None:
        path = make_kek(tmp_path)
        status = kek_status(replace(settings, kek_file=path))
        assert status.available and status.current_version == 1
        assert path.read_bytes().hex() not in repr(status)
        assert kek_status(replace(settings, kek_file=None)).reason.startswith("not_configured")

    @pytest.mark.parametrize(("name", "parsed"), [("kek_v1", ("kek", 1)), ("techi_kek_v12", ("techi_kek", 12)),
                                                  ("kekv3", ("kek", 3))])  # fmt: skip
    def test_version_names(self, name: str, parsed: tuple[str, int]) -> None:
        assert parse_version(Path(name)) == parsed

    @posix_only
    def test_new_key_files_are_0400_and_never_overwritten(self, tmp_path: Path) -> None:
        path = tmp_path / "keys" / "kek_v1"
        write_new_key(path)
        assert path.stat().st_size == KEK_BYTES and (path.stat().st_mode & 0o777) == 0o400
        with pytest.raises(KekUnavailable, match="exists"):
            write_new_key(path)


class TestEnvelope:
    def store(self, tmp_path: Path) -> SecretStore:
        return SecretStore(load_keyring(make_kek(tmp_path)))

    def test_round_trip_and_unique_nonces(self, tmp_path: Path) -> None:
        store = self.store(tmp_path)
        one = store.seal(
            b"JBSWY3DPEHPK3PXP", kind="totp_secret", owner_type="operator", owner_id="op1"
        )
        two = store.seal(
            b"JBSWY3DPEHPK3PXP", kind="totp_secret", owner_type="operator", owner_id="op1"
        )
        assert one.nonce != two.nonce and one.ciphertext != two.ciphertext
        assert one.fingerprint == two.fingerprint  # same value, recognisable without showing it
        with store.use(one) as value:
            assert bytes(value) == b"JBSWY3DPEHPK3PXP"
            held = value
        assert bytes(held) == b"\0" * 16  # zeroed after use (best-effort)
        assert b"JBSWY3DP" not in one.ciphertext and "JBSWY" not in repr(one)

    @pytest.mark.parametrize("field", ["id", "kind", "owner_type", "owner_id"])
    def test_aad_binds_the_record(self, tmp_path: Path, field: str) -> None:
        store = self.store(tmp_path)
        sealed = store.seal(b"value", kind="totp_secret", owner_type="operator", owner_id="op1")
        changed = {"id": "other", "kind": "api_key", "owner_type": "ai_account", "owner_id": "op2"}
        moved = SealedSecret(**{**sealed.__dict__, field: changed[field]})
        with pytest.raises(CredentialError) as raised:
            store.open(moved)
        assert raised.value.code == "credential_invalid"

    def test_tampered_ciphertext_is_invalid(self, tmp_path: Path) -> None:
        store = self.store(tmp_path)
        sealed = store.seal(b"value", kind="api_key", owner_type="ai_account", owner_id="a1")
        flipped = bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:]
        with pytest.raises(CredentialError, match="decryption"):
            store.open(SealedSecret(**{**sealed.__dict__, "ciphertext": flipped}))

    def test_missing_key_version_is_key_missing(self, tmp_path: Path) -> None:
        store = self.store(tmp_path)
        sealed = store.seal(b"value", kind="api_key", owner_type="ai_account", owner_id="a1")
        with pytest.raises(CredentialError) as raised:
            store.open(SealedSecret(**{**sealed.__dict__, "key_version": 7}))
        assert raised.value.code == "credential_key_missing"

    def test_other_key_never_decrypts(self, tmp_path: Path) -> None:
        sealed = self.store(tmp_path / "a").seal(b"v", kind="api_key", owner_type="ai_account",
                                                 owner_id="a1")  # fmt: skip
        with pytest.raises(CredentialError, match="decryption"):
            self.store(tmp_path / "b").open(sealed)

    @pytest.mark.parametrize(
        "bad", [{"kind": "plaintext"}, {"owner_type": "user"}, {"owner_id": "a|b"}]
    )
    def test_invalid_records_are_refused(self, tmp_path: Path, bad: dict[str, str]) -> None:
        args = {"kind": "api_key", "owner_type": "ai_account", "owner_id": "a1", **bad}
        with pytest.raises(CredentialError):
            self.store(tmp_path).seal(b"v", **args)
        with pytest.raises(CredentialError):
            self.store(tmp_path / "x").seal(
                b"", kind="api_key", owner_type="ai_account", owner_id="a"
            )

    def test_aad_format(self) -> None:
        assert (
            aad("id1", "totp_secret", "operator", "op1") == b"techi/v1|id1|totp_secret|operator|op1"
        )


class TestRecovery:
    PASS = "correct horse battery staple"

    def test_round_trip_and_wrong_passphrase(self) -> None:
        key = os.urandom(32)
        doc = recovery.wrap(key, 3, "abc123", self.PASS, n=2**14)
        assert key.hex() not in json.dumps(doc)
        restored = recovery.unwrap(doc, self.PASS, allow_weak_kdf=True)
        assert bytes(restored.key) == key and restored.key_version == 3
        with pytest.raises(recovery.RecoveryError, match="wrong passphrase"):
            recovery.unwrap(doc, self.PASS + "x", allow_weak_kdf=True)
        tampered = {**doc, "key_version": 4}  # AAD binds the version
        with pytest.raises(recovery.RecoveryError):
            recovery.unwrap(tampered, self.PASS, allow_weak_kdf=True)

    def test_weak_cost_and_short_passphrase_are_refused(self) -> None:
        doc = recovery.wrap(os.urandom(32), 1, "id", self.PASS, n=2**14)
        with pytest.raises(recovery.RecoveryError, match="cost"):
            recovery.unwrap(doc, self.PASS)
        with pytest.raises(recovery.RecoveryError, match="16 characters"):
            recovery.wrap(os.urandom(32), 1, "id", "short")

    def test_default_cost_is_scrypt_2_17(self) -> None:
        assert (recovery.SCRYPT_N, recovery.SCRYPT_R, recovery.SCRYPT_P) == (2**17, 8, 1)

    @pytest.mark.parametrize("text", ["not json", "[]", '{"format": "x"}'])
    def test_malformed_files(self, text: str) -> None:
        with pytest.raises(recovery.RecoveryError):
            recovery.unwrap(recovery.loads(text) if text.startswith("{") else {}, self.PASS)


class TestSecretsCli:
    """T-KEK-02 / T-KEK-04 through the real command entry points."""

    def run(
        self, settings: ApiSettings, *argv: str, answers: list[str] | None = None
    ) -> tuple[int, list[str]]:
        import argparse

        parser = argparse.ArgumentParser()
        secrets_cli.add_parser(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["secrets", *argv])
        lines: list[str] = []
        queue = list(answers or [])
        code = secrets_cli.run(args, settings, prompt=lambda _: queue.pop(0), out=lines.append)
        return code, lines

    def test_init_refuses_when_a_kek_exists(self, settings: ApiSettings, tmp_path: Path) -> None:
        path = tmp_path / "keys" / "kek_v1"
        configured = replace(settings, kek_file=path)
        assert self.run(configured, "init")[0] == 0
        assert self.run(configured, "init")[0] == 2  # configured KEK exists
        assert self.run(configured, "init", "--out", str(tmp_path / "keys" / "kek_v2"))[0] == 2
        code, _ = self.run(
            configured, "init", "--rotation", "--out", str(tmp_path / "keys" / "kek_v2")
        )
        assert code == 0
        assert (
            self.run(
                configured, "init", "--rotation", "--out", str(tmp_path / "keys" / "kek_v1b1")
            )[0]
            == 2
        )

    def test_init_is_never_reachable_from_startup_or_the_web(self, client: Any) -> None:
        import maq_api.app as app_module
        import maq_api.context as context_module

        for module in (app_module, context_module):
            source = Path(module.__file__).read_text(encoding="utf-8")
            assert "write_new_key" not in source and "secrets_cli" not in source
        paths = {getattr(r, "path", "") for r in client.app.routes}
        assert not any("secret" in p or "kek" in p for p in paths)

    def test_export_import_round_trip(self, settings: ApiSettings, tmp_path: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        monkeypatch.setattr(recovery, "SCRYPT_N", 2**14)  # fast in tests; the format records n
        key_path = make_kek(tmp_path / "keys")
        configured = replace(settings, kek_file=key_path)
        out = tmp_path / "recovery.json"
        p = TestRecovery.PASS
        assert (
            self.run(configured, "export-recovery", "--out", str(out), answers=[p, p + "x"])[0] == 2
        )
        assert self.run(configured, "export-recovery", "--out", str(out), answers=[p, p])[0] == 0
        assert key_path.read_bytes().hex() not in out.read_text()
        assert self.run(configured, "export-recovery", "--out", str(out), answers=[p, p])[0] == 2
        restored = tmp_path / "restored" / "kek_v1"
        assert self.run(configured, "import-recovery", "--in", str(out), "--out", str(restored),
                        answers=["wrong passphrase value"])[0] == 2  # fmt: skip
        assert (
            self.run(
                configured,
                "import-recovery",
                "--in",
                str(out),
                "--out",
                str(tmp_path / "restored" / "kek_v2"),
                answers=[p],
            )[0]
            == 2
        )  # version mismatch
        assert self.run(configured, "import-recovery", "--in", str(out), "--out", str(restored),
                        answers=[p])[0] == 0  # fmt: skip
        assert restored.read_bytes() == key_path.read_bytes()

    def test_status_exit_codes(self, settings: ApiSettings, tmp_path: Path) -> None:
        assert self.run(replace(settings, kek_file=tmp_path / "kek_v1"), "status")[0] == 1
        code, lines = self.run(replace(settings, kek_file=make_kek(tmp_path)), "status")
        report = json.loads(lines[0])
        assert code == 0 and report["available"] and report["current_version"] == 1

    def test_cli_entry_point(self, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                             capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        monkeypatch.setenv("MAQ_API_KEK_FILE", str(tmp_path / "k" / "kek_v1"))
        assert cli.main(["secrets", "init"]) == 0
        assert cli.main(["secrets", "init"]) == 2
        assert "refused" in capsys.readouterr().err


class TestRotation:
    """T-KEK-03 over real 0004 rows (SQLite)."""

    def setup_db(self, tmp_path: Path) -> tuple[Database, Path]:
        db = Database(f"sqlite:///{tmp_path / 'r.db'}")
        db.upgrade()
        key = make_kek(tmp_path / "keys", "kek_v1")
        store = SecretStore(load_keyring(key))
        with db.session() as session:
            op = Operator(username="ops", password_hash="x")
            session.add(op)
            session.flush()
            for i in range(3):
                sealed = store.seal(f"secret-{i}".encode(), kind="api_key", owner_type="ai_account",
                                    owner_id=f"acct{i}")  # fmt: skip
                session.add(Credential(**sealed.__dict__, created_by=op.id))
        return db, key

    def test_rotation_reencrypts_every_row_and_old_key_can_retire(self, settings: ApiSettings,
                                                                  tmp_path: Path) -> None:  # fmt: skip
        db, key = self.setup_db(tmp_path)
        configured = replace(settings, database_url=db.url, kek_file=key)
        new = make_kek(tmp_path / "keys", "kek_v2")
        lines: list[str] = []
        with pytest.raises(KekUnavailable, match="current"):  # v1 is still current
            rotation.retire_command(configured, 1, lines.append)
        assert rotation.rotate_command(configured, new, lines.append) == 0
        after = replace(configured, kek_file=new)
        assert rotation.verify_rows(after) == {
            "total": 3,
            "ok": 3,
            "failed": {},
            "by_version": {"v2": 3},
        }
        assert rotation.retire_command(after, 1, lines.append, delete=True) == 0
        assert not key.exists()
        with db.session() as session:
            values = []
            ring = load_keyring(new)
            for row in session.scalars(select(Credential)):
                with SecretStore(ring).use(rotation.sealed_of(row)) as value:
                    values.append(bytes(value))
        assert sorted(values) == [b"secret-0", b"secret-1", b"secret-2"]
        db.dispose()

    def test_failure_midway_rolls_back(self, settings: ApiSettings, tmp_path: Path) -> None:
        db, key = self.setup_db(tmp_path)
        with db.session() as session:  # corrupt one row: rotation must not half-apply
            row = session.scalars(select(Credential).order_by(Credential.owner_id)).all()[1]
            row.ciphertext = b"\0" * len(row.ciphertext)
        configured = replace(settings, database_url=db.url, kek_file=key)
        before = rotation.verify_rows(configured)
        assert before["failed"] == {"credential_invalid": 1}
        assert (
            rotation.rotate_command(configured, make_kek(tmp_path / "keys", "kek_v2"), print) == 1
        )
        assert rotation.verify_rows(configured)["by_version"] == {"v1": 3}  # nothing moved
        db.dispose()

    def test_rotation_needs_a_newer_key(self, settings: ApiSettings, tmp_path: Path) -> None:
        db, key = self.setup_db(tmp_path)
        configured = replace(settings, database_url=db.url, kek_file=key)
        with pytest.raises(KekUnavailable, match="newer"):
            rotation.rotate_command(configured, make_kek(tmp_path / "other", "kek_v1"), print)
        db.dispose()


def test_no_key_material_in_rows_or_logs(settings: ApiSettings, tmp_path: Path,
                                         caplog: pytest.LogCaptureFixture) -> None:  # fmt: skip
    """T-KEK-05: neither the KEK nor a plaintext appears in DB rows, logs or command output."""
    key = make_kek(tmp_path / "keys")
    db = Database(f"sqlite:///{tmp_path / 'k.db'}")
    db.upgrade()
    with caplog.at_level(logging.DEBUG):
        store = SecretStore(load_keyring(key))
        sealed = store.seal(
            b"PLAINTEXT-CANARY-123", kind="api_key", owner_type="ai_account", owner_id="a"
        )
        with db.session() as session:
            session.add(Credential(**sealed.__dict__))
        lines: list[str] = []
        rotation_report = rotation.verify_rows(replace(settings, database_url=db.url, kek_file=key))
        lines.append(json.dumps(rotation_report))
    raw = (tmp_path / "k.db").read_bytes()
    kek = key.read_bytes()
    assert kek not in raw and kek.hex().encode() not in raw
    assert b"PLAINTEXT-CANARY-123" not in raw
    text = caplog.text + "".join(lines)
    assert kek.hex() not in text and "PLAINTEXT-CANARY" not in text
    db.dispose()
