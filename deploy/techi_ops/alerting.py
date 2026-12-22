"""``techi-alert``: Telegram or e-mail delivery of the health-check outbox and a heartbeat probe (P1-08, OD-27).

OD-27 is DECIDED (e-mail, operator 2026-11-30) but the sender is NOT configured: no provider, account or
credential exists. Without the sender config every mail action is BLOCKED (exit 3) and the alerts stay in
the outbox. Standard library only; dry run by default. Runbook: deploy/runbooks/alerting.md.

    techi-alert drain      [--config FILE] [--outbox FILE] [--ledger FILE] [--execute]
                           [--requeue ID|all] [--acknowledge ID|all]
    techi-alert test-alert [--config FILE] [--outbox FILE] [--execute]
    techi-alert telegram-chats --token-file FILE
    techi-alert heartbeat  [--report FILE] [--max-age-minutes 15] [--json]

drain
    Reads the complete lines of the outbox (``techi-healthcheck --notify outbox:FILE``: JSONL, 0600,
    append-only) and sends ONE mail per alert not yet delivered, oldest first, at most ``max_per_run`` per
    run and ``max_per_hour`` per rolling hour. Delivery state is an append-only ledger (JSONL, 0600, fsync
    per record). The outbox is never changed or deleted. An alert is identified by its line number and the
    sha256 of the line; a ledger that no longer matches the outbox (rewritten or truncated) is refused, so
    nothing is re-sent.

    * ``sending`` is recorded BEFORE the message data, ``delivered`` after the server accepted it: a
      delivered alert is never sent again;
    * a transient failure (a refused MAIL command, a connection, TLS or timeout error before the data
      phase) is ``failed``: the run stops and the next run retries it. A 4xx reply to RCPT or DATA is ``failed``
      too, but it concerns one message: the run goes on with the next alert;
    * a permanent refusal of THIS message (a 5xx reply to RCPT or DATA, for example a spam filter) is
      ``rejected`` with the SMTP code only: never retried, and the run continues with the next alert (no
      head-of-line blocking). Three consecutive rejections stop the run (most likely a configuration
      problem; the remaining alerts stay pending);
    * AMBIGUOUS (at most once): a connection lost during the data phase is ``uncertain``, and an alert left
      in ``sending`` (killed between the two records) counts the same way. The mail may have arrived, so it
      is never retried automatically. While any ambiguous alert exists every run says so and exits 4.
      The operator checks the mailbox and appends a new ledger record (the ledger is never edited):
      ``--acknowledge ID`` (it arrived: done) or ``--requeue ID`` (it did not: send it again); ``all``
      applies to every ambiguous alert;
    * alerts older than ``max_alert_age_hours`` are recorded ``expired`` and never sent (a backlog after a
      long outage, or at the first activation, is not mailed). Never the last alert of a check that is still
      critical: it is sent however old it is. A reminder that a later alert of its check replaced expires too;
    * a line that is not a health-check alert (torn by an interrupted write) is reported itself: one message
      for the last such line, because an alert may be missing; the others are recorded ``invalid``.

    Dry run (default): validates the config and the credential file's owner and mode (the password is not
    read), renders the exact messages of this run, opens no connection and writes nothing.

    Transport: ``security`` is ``starttls`` (the server must offer STARTTLS; never a plaintext fallback) or
    ``tls`` (implicit TLS). Certificate and host name are always verified (``ssl.create_default_context``,
    TLS 1.2 or newer; ``ca_file`` only adds a private CA). The password comes only from ``credential_file``,
    named in the config: a regular file of the running user without group/other access (opened with
    O_NOFOLLOW and checked on the open descriptor), one ASCII line. Never from the environment, never
    printed, never written to the ledger; errors name only the exception class or the SMTP code.

    Telegram (operator direction 2026-12-22; ``telegram.py``): a config with the format
    ``techi-alert-telegram/1`` sends the same alerts to one chat through the Bot API, with the same ledger
    rules, limits and exit codes. A refusal (4xx) is transient: it means the token, the chat or the rate. Only
    400 and 413 can mean this message: a short plain form is sent at once in its place, so one message never
    holds back the others; if that is refused too, the chat is the reason and the alerts stay pending. The text has no address and no long number (``_public``), because Telegram stores it. Each
    channel has its own config and its own ledger::

    {"format": "techi-alert-telegram/1", "chat_id": 123456789, "credential_file": "...",
     "max_per_run": 10, "max_per_hour": 30, "max_alert_age_hours": 24, "timeout_seconds": 30,
     "subject_prefix": "[TECHI]", "host_label": "production VM"}

telegram-chats
    Set-up only: the ids of the chats that wrote to the bot, so the operator can fill in ``chat_id`` without
    putting the token into a URL or the shell history.

test-alert
    Appends one synthetic ``test_alert`` line to the outbox (``--execute``); the next ``drain`` delivers it
    through the normal path (end-to-end test of the mail route). BLOCKED (exit 3) like ``drain`` while the
    sender is not configured, so no synthetic line reaches the outbox before a sender exists.

heartbeat
    The dead-man primitive for an external checker: exit 0 while the health-check report (written every
    timer run, 0644, names and levels only) is younger than ``--max-age-minutes``; exit 2 when it is stale,
    missing or unreadable. Prints one sanitized line (age and overall level only).

Config (``/etc/techi/alert-mail.json``; a regular file of the running user, not group/world writable;
closed keys; any ``<placeholder>`` value counts as not configured)::

    {"format": "techi-alert-mail/1", "smtp_host": "...", "smtp_port": 587, "security": "starttls",
     "from": "...", "to": ["..."], "username": "...", "credential_file": "...",
     "max_per_run": 10, "max_per_hour": 30, "max_alert_age_hours": 24, "timeout_seconds": 30,
     "subject_prefix": "[TECHI]", "host_label": "production VM", "ca_file": null}

Exit status: 0 done (or nothing to do); 1 a send or the connection failed (transient: retried next run) or
an alert was permanently rejected (recorded); 2 refused (bad config, credential file, ledger mismatch,
another drain running is 1); 3 BLOCKED (sender not configured); 4 ambiguous alerts wait for the operator
(``--acknowledge`` / ``--requeue``; takes precedence over 1).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import itertools
import json
import os
import re
import smtplib
import ssl
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime
from functools import partial
from pathlib import Path
from typing import Any, Final

from deploy.techi_ops import telegram
from deploy.techi_ops.common import Blocked, OpsError, Refused, append_line, dump_json

FORMAT: Final = "techi-alert-mail/1"
TELEGRAM_FORMAT: Final = "techi-alert-telegram/1"
LEDGER_FORMAT: Final = "techi-alert-delivery/1"
DEFAULT_CONFIG: Final = Path("/etc/techi/alert-mail.json")
DEFAULT_OUTBOX: Final = Path("/var/lib/techi-ops/alerts.jsonl")
DEFAULT_LEDGER: Final = Path("/var/lib/techi-ops/alert-mail-ledger.jsonl")
DEFAULT_REPORT: Final = Path("/var/lib/techi-host-health/health.json")
REQUIRED: Final = frozenset({"format", "smtp_host", "smtp_port", "security", "from", "to"})
DEFAULTS: Final[dict[str, Any]] = {
    "username": None,
    "credential_file": None,
    "ca_file": None,
    "max_per_run": 10,
    "max_per_hour": 30,
    "max_alert_age_hours": 24,
    "timeout_seconds": 30,
    "subject_prefix": "[TECHI]",
    "host_label": "production VM",
}
BOUNDS: Final = {
    "max_per_run": (1, 50),
    "max_per_hour": (1, 200),
    "max_alert_age_hours": (1, 720),
    "timeout_seconds": (5, 120),
}
MAX_RECIPIENTS: Final = 5
ADDRESS: Final = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
HOST: Final = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
IPV4: Final = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
LONG_NUMBER: Final = re.compile(r"\b\d{6,}\b")  # an account number, never a time stamp (those hold letters)
CONTROL: Final = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029\ud800-\udfff]+")  # a lone surrogate stops a send
TS_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"
DONE: Final = frozenset({"delivered", "expired", "invalid", "rejected", "acknowledged"})
UNCERTAIN: Final = frozenset({"sending", "uncertain"})
EXIT_AMBIGUOUS: Final = 4
MAX_CONSECUTIVE_REJECTIONS: Final = 3
PER_MESSAGE: Final = ("RCPT ", "DATA ", "SMTPDataError ")  # SMTP refusals of one message, not of the session
NOT_CONFIGURED: Final = (
    "the e-mail sender is not configured (OD-27 decided e-mail; no provider, account or credential "
    "exists yet): {path} is absent. Alerts stay in the outbox; see deploy/runbooks/alerting.md"
)


# ---------------------------------------------------------------------- configuration
@dataclass(frozen=True)
class MailConfig:
    host: str
    port: int
    security: str
    sender: str
    to: tuple[str, ...]
    username: str | None = None
    credential_file: Path | None = None
    ca_file: Path | None = None
    max_per_run: int = 10
    max_per_hour: int = 30
    max_alert_age_hours: int = 24
    timeout_seconds: int = 30
    subject_prefix: str = "[TECHI]"
    host_label: str = "production VM"


@dataclass(frozen=True)
class TelegramConfig:
    chat_id: int
    credential_file: Path  # the bot token
    ca_file: Path | None = None  # public certificate authorities only
    max_per_run: int = 10
    max_per_hour: int = 30
    max_alert_age_hours: int = 24
    timeout_seconds: int = 30
    subject_prefix: str = "[TECHI]"
    host_label: str = "production VM"


Config = MailConfig | TelegramConfig


def _require_own_file(path: Path, what: str, *, private: bool) -> None:
    """A regular file (no symlink) of the running user; ``private`` = no group/other access at all,
    otherwise not group/other writable."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise Refused(f"{what} {path} does not exist") from None
    if not stat.S_ISREG(info.st_mode):
        raise Refused(f"{what} {path} must be a regular file (not a symlink)")
    if os.name != "posix":
        return
    if info.st_uid != os.geteuid():
        raise Refused(f"{what} {path} must be owned by the user running techi-alert")
    mode = stat.S_IMODE(info.st_mode)
    if private and mode & 0o077:
        raise Refused(f"{what} {path} must not be accessible to group/other (chmod 0600)")
    if not private and mode & 0o022:
        raise Refused(f"{what} {path} must not be writable by group/other")


def _placeholders(value: Any) -> bool:
    if isinstance(value, str):
        return "<" in value or ">" in value
    if isinstance(value, list):
        return any(_placeholders(item) for item in value)
    return False


def _bounded(raw: dict[str, Any], key: str) -> int:
    value = raw[key]
    low, high = BOUNDS[key]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Refused(f"config {key}: an integer {low}..{high}")
    return value


def _text(raw: dict[str, Any], key: str, limit: int) -> str:
    value = raw[key]
    if not isinstance(value, str) or not value or len(value) > limit or CONTROL.search(value):
        raise Refused(f"config {key}: a short single-line text")
    return value


def parse_config(raw: Any) -> MailConfig:
    if not isinstance(raw, dict):
        raise Refused("config: a JSON object")
    unknown = set(raw) - REQUIRED - set(DEFAULTS)
    if unknown:
        raise Refused(f"config: unknown keys {sorted(unknown)}")
    missing = REQUIRED - set(raw)
    if missing:
        raise Refused(f"config: missing keys {sorted(missing)}")
    if any(_placeholders(value) for value in raw.values()):
        raise Blocked("the e-mail sender config still holds <placeholders>: not configured (OD-27)")
    values = {**DEFAULTS, **raw}
    if values["format"] != FORMAT:
        raise Refused(f"config format: {FORMAT}")
    host = values["smtp_host"]
    if not isinstance(host, str) or not HOST.fullmatch(host):
        raise Refused("config smtp_host: a host name")
    port = values["smtp_port"]
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        raise Refused("config smtp_port: 1..65535")
    if values["security"] not in ("starttls", "tls"):
        raise Refused("config security: starttls or tls (plaintext SMTP is never used)")
    sender = values["from"]
    if not isinstance(sender, str) or not ADDRESS.fullmatch(sender):
        raise Refused("config from: one e-mail address")
    to = values["to"]
    if (not isinstance(to, list) or not 0 < len(to) <= MAX_RECIPIENTS
            or not all(isinstance(a, str) and ADDRESS.fullmatch(a) for a in to)):  # fmt: skip
        raise Refused(f"config to: a list of 1..{MAX_RECIPIENTS} e-mail addresses")
    username, credential = values["username"], values["credential_file"]
    if (username is None) != (credential is None):
        raise Refused("config: username and credential_file go together (both or neither)")
    if username is not None and (not isinstance(username, str) or not username
                                 or CONTROL.search(username)):  # fmt: skip
        raise Refused("config username: a non-empty single-line text")
    paths: dict[str, Path | None] = {}
    for key in ("credential_file", "ca_file"):
        value = values[key]
        if value is not None and (not isinstance(value, str) or not value.startswith("/")):
            raise Refused(f"config {key}: an absolute path")
        paths[key] = Path(value) if value is not None else None
    return MailConfig(
        host=host,
        port=port,
        security=values["security"],
        sender=sender,
        to=tuple(to),
        username=username,
        credential_file=paths["credential_file"],
        ca_file=paths["ca_file"],
        max_per_run=_bounded(values, "max_per_run"),
        max_per_hour=_bounded(values, "max_per_hour"),
        max_alert_age_hours=_bounded(values, "max_alert_age_hours"),
        timeout_seconds=_bounded(values, "timeout_seconds"),
        subject_prefix=_text(values, "subject_prefix", 40),
        host_label=_text(values, "host_label", 60),
    )


def parse_telegram(raw: dict[str, Any]) -> TelegramConfig:
    required, optional = {"format", "chat_id", "credential_file"}, {*BOUNDS, "subject_prefix", "host_label"}
    if set(raw) - required - optional or required - set(raw):
        raise Refused(f"config: exactly the keys {sorted(required)}, optionally {sorted(optional)}")
    if any(_placeholders(value) for value in raw.values()):
        raise Blocked("the Telegram config still holds <placeholders>: not configured")
    values = {**DEFAULTS, **raw}
    chat, token = values["chat_id"], values["credential_file"]
    if isinstance(chat, bool) or not isinstance(chat, int) or chat == 0:
        raise Refused("config chat_id: the numeric id that `techi-alert telegram-chats` prints")
    if not isinstance(token, str) or not token.startswith("/"):
        raise Refused("config credential_file: an absolute path")
    return TelegramConfig(
        chat_id=chat,
        credential_file=Path(token),
        max_per_run=_bounded(values, "max_per_run"),
        max_per_hour=_bounded(values, "max_per_hour"),
        max_alert_age_hours=_bounded(values, "max_alert_age_hours"),
        timeout_seconds=_bounded(values, "timeout_seconds"),
        subject_prefix=_text(values, "subject_prefix", 40),
        host_label=_text(values, "host_label", 60),
    )


def load_config(path: Path) -> Config:
    """The sender config; absent = BLOCKED (the production state), wrong = Refused."""
    if not path.exists() and not path.is_symlink():
        raise Blocked(NOT_CONFIGURED.format(path=path))
    _require_own_file(path, "sender config", private=False)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused(f"sender config {path} is not valid JSON") from None
    is_telegram = isinstance(raw, dict) and raw.get("format") == TELEGRAM_FORMAT
    config: Config = parse_telegram(raw) if is_telegram else parse_config(raw)
    if config.credential_file is not None:
        _require_own_file(config.credential_file, "credential file", private=True)
    if config.ca_file is not None:
        _require_own_file(config.ca_file, "CA file", private=False)
    return config


def read_password(config: Config) -> str:
    """The SMTP password from the credential file: opened without following a symlink, owner and mode
    checked on the OPEN descriptor (no check-then-open race), one ASCII line. Errors never quote it."""
    path = config.credential_file
    if path is None:
        return ""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        raise Refused(f"credential file {path} cannot be opened (missing, or a symlink)") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(f"credential file {path} must be a regular file")
        if os.name == "posix" and info.st_uid != os.geteuid():
            raise Refused(f"credential file {path} must be owned by the user running techi-alert")
        if os.name == "posix" and stat.S_IMODE(info.st_mode) & 0o077:
            raise Refused(
                f"credential file {path} must not be accessible to group/other (chmod 0600)"
            )
        chunks = []
        while chunk := os.read(fd, 4096):
            chunks.append(chunk)
            if sum(map(len, chunks)) > 4096:
                raise Refused(f"credential file {path} is too large for one password line")
    finally:
        os.close(fd)
    raw = b"".join(chunks).rstrip(b"\r\n")
    if not raw.isascii():
        raise Refused(
            f"credential file {path}: the password must be ASCII (SMTP AUTH sends it as ASCII)"
        )
    value = raw.decode("ascii")
    if not value or "\n" in value or "\r" in value:
        raise Refused(f"credential file {path}: exactly one non-empty line")
    return value


# ---------------------------------------------------------------------- outbox and ledger
@dataclass(frozen=True)
class Alert:
    line: int  # 1-based line number in the outbox
    sha256: str  # of the line's bytes (without the newline)
    event: dict[str, Any] | None  # None = not a health-check alert

    @property
    def id(self) -> str:
        return f"{self.line}-{self.sha256[:16]}"


def _event(raw: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    if not all(isinstance(value.get(k), str) and value.get(k) for k in ("ts", "check", "to")):
        return None
    try:
        datetime.strptime(value["ts"], TS_FORMAT)
    except ValueError:
        return None
    return value


def read_outbox(path: Path) -> list[Alert]:
    """Complete lines only: a last line without its newline is still being written and waits."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    complete = data.split(b"\n")[:-1]
    return [
        Alert(n, hashlib.sha256(raw).hexdigest(), _event(raw)) for n, raw in enumerate(complete, 1)
    ]


@dataclass
class Ledger:
    path: Path
    records: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def read(cls, path: Path) -> Ledger:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return cls(path)
        records = []
        for number, raw in enumerate(data.split(b"\n")[:-1], 1):  # a torn last line is ignored
            try:
                record = json.loads(raw)
            except (UnicodeDecodeError, ValueError):
                raise Refused(
                    f"delivery ledger {path}:{number} is damaged; nothing is sent"
                ) from None
            if not isinstance(record, dict) or record.get("format") != LEDGER_FORMAT:
                raise Refused(f"delivery ledger {path}:{number} is not a {LEDGER_FORMAT} record")
            records.append(record)
        return cls(path, records)

    def last(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for record in self.records:
            out[str(record.get("id"))] = record
        return out

    def delivered_since(self, since: datetime) -> int:
        stamp = since.strftime(TS_FORMAT)
        return sum(
            1 for r in self.records if r.get("state") == "delivered" and str(r.get("at")) >= stamp
        )

    def append(self, alert: Alert, state: str, now: datetime, **extra: str) -> None:
        record = {"format": LEDGER_FORMAT, "id": alert.id, "line": alert.line, "sha256": alert.sha256,
                  "state": state, "at": now.strftime(TS_FORMAT), **extra}  # fmt: skip
        try:
            self._drop_torn_tail()
            append_line(self.path, json.dumps(record, sort_keys=True))
        except OSError as error:
            raise OpsError(f"delivery ledger {self.path} cannot be written ({type(error).__name__})") from None
        self.records.append(record)

    def _drop_torn_tail(self) -> None:
        """A last line without its newline was never a record (``read`` ignores it). Ended by the next record it
        would read as damage and stop every later alert, so it is cut off. The caller holds the drain lock."""
        if not self.path.exists():
            return
        data = self.path.read_bytes()
        if data and not data.endswith(b"\n"):
            os.truncate(self.path, data.rfind(b"\n") + 1)


def check_consistency(alerts: list[Alert], ledger: Ledger) -> None:
    """Every ledger entry must still point at the same outbox line; otherwise the outbox was rewritten
    or truncated and nothing is sent (a delivered alert must never be sent again)."""
    for record in ledger.last().values():
        line, digest = record.get("line"), record.get("sha256")
        if (not isinstance(line, int) or line < 1 or line > len(alerts)
                or alerts[line - 1].sha256 != digest):  # fmt: skip
            raise Refused("the outbox no longer matches the delivery ledger (rewritten or truncated); "
                          "nothing is sent. Restore the outbox or start a new ledger deliberately "
                          "(deploy/runbooks/alerting.md)")  # fmt: skip


@dataclass
class Plan:
    send: list[Alert] = field(default_factory=list)
    expire: list[Alert] = field(default_factory=list)
    invalid: list[Alert] = field(default_factory=list)
    ambiguous: list[Alert] = field(default_factory=list)
    deferred: int = 0
    delivered: int = 0

    def summary(self) -> dict[str, int]:
        return {"send": len(self.send), "expire": len(self.expire), "invalid": len(self.invalid),
                "ambiguous": len(self.ambiguous), "deferred": self.deferred,
                "already_delivered": self.delivered}  # fmt: skip


def plan(alerts: list[Alert], ledger: Ledger, config: Config, now: datetime) -> Plan:
    result = Plan()
    last = ledger.last()
    requeued = {record.get("id") for record in ledger.records if record.get("state") == "requeued"}
    sendable: list[Alert] = []
    damaged: list[Alert] = []
    oldest = (now - timedelta(hours=config.max_alert_age_hours)).strftime(TS_FORMAT)
    newest = {alert.event["check"]: alert.line for alert in alerts if alert.event}  # last line of each check
    for alert in alerts:
        state = (last.get(alert.id) or {}).get("state")
        if state in DONE:
            result.delivered += state == "delivered"
            continue
        if state in UNCERTAIN:  # requeued alerts carry the state "requeued" and are pending again
            result.ambiguous.append(alert)
            continue
        if alert.event is None:
            damaged.append(alert)
            continue
        current = newest[alert.event["check"]] == alert.line
        still_critical = current and alert.event["to"] == "crit"
        replaced = alert.event.get("reminder") is True and not current
        by_operator = alert.id in requeued  # the operator was told that it is sent again
        if not by_operator and (replaced or (alert.event["ts"] < oldest and not still_critical)):
            result.expire.append(alert)
        else:
            sendable.append(alert)
    if damaged:
        last_damaged = damaged[-1]
        # its own time is unknown (the next readable line is at least as young), so it never expires
        ts = next((a.event["ts"] for a in alerts[last_damaged.line:] if a.event), now.strftime(TS_FORMAT))
        sendable.append(replace(last_damaged, event={
            "ts": ts, "check": "alert_outbox", "from": "ok", "to": "warn",
            "detail": f"line {last_damaged.line} of the alert outbox is damaged: an alert may be missing. "
                      "See the state of every check: techi-healthcheck on the host"}))  # fmt: skip
        sendable.sort(key=lambda alert: alert.line)
        result.invalid = damaged[:-1]
    # alerts the mail server refused one by one go last, the longest untried first: none keeps another from its turn
    def turn(alert: Alert) -> tuple[bool, str, int]:
        record = last.get(alert.id) or {}
        refused = str(record.get("error", "")).startswith(PER_MESSAGE)
        return refused, str(record.get("at")) if refused else "", alert.line

    sendable.sort(key=turn)
    budget = min(config.max_per_run,
                 max(0, config.max_per_hour - ledger.delivered_since(now - timedelta(hours=1))))  # fmt: skip
    result.send, result.deferred = sendable[:budget], max(0, len(sendable) - budget)
    return result


# ---------------------------------------------------------------------- messages
def _clean(value: Any, limit: int) -> str:
    text = CONTROL.sub(" ", "?" if value is None else str(value)).strip()
    return text[:limit] or "?"


def _report(event: dict[str, Any]) -> list[tuple[str, str]]:
    """The (style, text) lines of a report event (``techi-daily-summary``), cleaned and bounded; else empty."""
    lines = event.get("report")
    if not isinstance(lines, list):
        return []
    return [(str(line[0]), CONTROL.sub(" ", str(line[1])).rstrip()[:200]) for line in lines[:80]
            if isinstance(line, (list, tuple)) and len(line) == 2]  # fmt: skip


def _report_html(lines: list[tuple[str, str]]) -> str:
    """Telegram's HTML: titles bold, table lines in one fixed-width block. All text is masked and escaped."""
    out, size = [], 0
    for style, block in itertools.groupby(lines, key=lambda line: line[0]):
        kept = []
        for _, raw in block:
            text = _public(raw)
            size += len(text) + 1
            if size > 3500:  # Telegram refuses more than 4096 characters
                break
            kept.append(html.escape(text, quote=False))
        if kept:
            text = "\n".join(kept)
            out.append(f"<pre>{text}</pre>" if style == "table" else f"<b>{text}</b>" if style == "title" else text)
    return "\n".join(out)


def render(alert: Alert, config: MailConfig, now: datetime) -> EmailMessage:
    event = alert.event or {}
    check, before, after = (_clean(event.get("check"), 40), _clean(event.get("from"), 10),
                            _clean(event.get("to"), 10))  # fmt: skip
    message = EmailMessage(policy=policy.SMTP)
    test = " (TEST)" if event.get("test") is True else ""
    message["Subject"] = (
        f"{config.subject_prefix} {config.host_label}: {check} {before} -> {after.upper()}{test}"
    )
    message["From"] = config.sender
    message["To"] = ", ".join(config.to)
    message["Date"] = format_datetime(now)
    message["Message-ID"] = f"<{alert.id}.techi-alert@{config.sender.rsplit('@', 1)[1]}>"
    message["Auto-Submitted"] = "auto-generated"
    message["X-TECHI-Alert-Id"] = alert.id
    message.set_content("\n".join([
        f"TECHI health check alert{test} ({config.host_label})",
        "",
        f"check:      {check}",
        f"transition: {before} -> {after}",
        f"time (UTC): {_clean(event.get('ts'), 20)}",
        f"detail:     {_clean(event.get('detail'), 1000)}",
        *(["", *(text for _, text in _report(event)), ""] if _report(event) else []),
        f"alert id:   {alert.id}",
        "",
        "Source: techi-healthcheck outbox, delivered by techi-alert (OD-27).",
        "On the host: journalctl -u techi-healthcheck --since -1h",
    ]) + "\n")  # fmt: skip
    return message


def _public(text: str) -> str:
    return LONG_NUMBER.sub("<number>", IPV4.sub("<address>", text))


def render_telegram(alert: Alert, config: TelegramConfig) -> str:
    event = alert.event or {}
    if lines := _report(event):
        return _report_html(lines)
    level = _clean(event.get("to"), 10)
    mark = {"crit": "\U0001f534", "warn": "\U0001f7e1", "ok": "\U0001f7e2"}.get(level, "\u26aa")
    test = " (TEST)" if event.get("test") is True else ""
    return "\n".join([
        f"{mark} {config.subject_prefix} {_clean(event.get('check'), 40)}: {_clean(event.get('from'), 10)}"
        f" -> {level.upper()}{test}",
        _public(_clean(event.get("detail"), 500)),
        f"{_clean(event.get('ts'), 20)} | {config.host_label} | {alert.id}",
    ])  # fmt: skip


def short_telegram(alert: Alert) -> str:
    """Plain ASCII without the detail: what is sent when Telegram refuses the message itself."""
    event = alert.event or {}
    check, before, after, ts = (re.sub(r"[^\x20-\x7e]", "?", _clean(event.get(key), 40))
                                for key in ("check", "from", "to", "ts"))  # fmt: skip
    return (f"[TECHI] {check}: {before} -> {after.upper()}\n"
            f"The full message was refused; it is in the outbox on the host.\n{ts} | {alert.id}")  # fmt: skip


# ---------------------------------------------------------------------- transport
Connect = Callable[[MailConfig, str], smtplib.SMTP]


def tls_context(config: Config) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=str(config.ca_file) if config.ca_file else None)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # a real check (not an assert, which python -O removes): never send without certificate AND host name
    if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
        raise Refused(
            "TLS context without certificate and host-name verification; refusing to send"
        )
    return context


def connect(config: MailConfig, password: str) -> smtplib.SMTP:
    """An authenticated session over a verified TLS channel; never plaintext, never unverified."""
    context = tls_context(config)
    smtp: smtplib.SMTP
    if config.security == "tls":
        smtp = smtplib.SMTP_SSL(config.host, config.port, timeout=config.timeout_seconds,
                                context=context)  # fmt: skip
    else:
        smtp = smtplib.SMTP(config.host, config.port, timeout=config.timeout_seconds)
    try:
        smtp.ehlo()
        if config.security == "starttls":
            if not smtp.has_extn("starttls"):
                raise smtplib.SMTPNotSupportedError("server does not offer STARTTLS")
            smtp.starttls(context=context)
            smtp.ehlo()
        if config.username:
            smtp.login(config.username, password)
    except BaseException:
        smtp.close()
        raise
    return smtp


def describe(error: BaseException) -> str:
    """A safe one-line description: the class, an SMTP code or a certificate reason; never the
    server's free text (it may echo what was sent) and never a credential."""
    name = type(error).__name__
    if isinstance(error, smtplib.SMTPResponseException):
        return f"{name} {error.smtp_code}"
    if isinstance(error, ssl.SSLCertVerificationError):
        return f"{name}: {_clean(error.verify_message, 80)}"
    if isinstance(error, smtplib.SMTPNotSupportedError):
        return f"{name}: {_clean(error.args[0] if error.args else '', 80)}"
    return name


def _refusal(code: int) -> str:
    """A refusal of this message: 5xx is permanent (``rejected``), anything else transient (``failed``)."""
    return "rejected" if 500 <= code < 600 else "failed"


def _send(smtp: smtplib.SMTP, config: MailConfig, message: EmailMessage,
          before_data: Callable[[], None]) -> tuple[str, str]:  # fmt: skip
    """(state, detail): ``delivered``; ``failed`` (transient, not delivered: retry); ``rejected``
    (permanent 5xx for this message, not delivered: never retried); ``uncertain`` (the connection broke
    in the data phase: the mail may have arrived). Any exception is caught; only its class or the SMTP
    code is reported (an exception text may echo what was sent)."""
    try:
        code, _ = smtp.mail(config.sender)
        if (
            code != 250
        ):  # the sender itself: a configuration matter for every alert, never per message
            return "failed", f"MAIL {code}"
        for recipient in config.to:
            code, _ = smtp.rcpt(recipient)
            if code not in (250, 251):
                with suppress(Exception):  # a server that hangs up now refused this alert all the same
                    smtp.rset()
                return _refusal(code), f"RCPT {code}"
    except Exception as error:  # nothing was sent yet: transient
        return "failed", describe(error)
    before_data()
    try:
        # bytes go out as they are: the SMTP policy already gives CRLF line ends
        code, _ = smtp.data(message.as_bytes())
    except smtplib.SMTPDataError as error:  # the DATA command itself was refused before any content
        with suppress(Exception):
            smtp.rset()  # the session stays usable for the next alert
        return _refusal(error.smtp_code), describe(error)
    except Exception as error:  # the content may have reached the server
        return "uncertain", describe(error)
    if code == 250:
        return "delivered", ""
    # data() returns the final reply instead of raising: 4xx/5xx = refused, not delivered
    return (_refusal(code) if 400 <= code < 600 else "uncertain"), f"DATA {code}"


@dataclass
class MailChannel:
    smtp: smtplib.SMTP
    config: MailConfig

    def deliver(self, alert: Alert, now: datetime, before: Callable[[], None]) -> tuple[str, str, dict[str, str]]:
        message = render(alert, self.config, now)
        state, detail = _send(self.smtp, self.config, message, before)
        return state, detail, {"message_id": str(message["Message-ID"])}

    def close(self) -> None:
        try:
            self.smtp.quit()
        except Exception:  # the session is over either way
            self.smtp.close()


@dataclass
class TelegramChannel:
    session: telegram.Session
    config: TelegramConfig

    def deliver(self, alert: Alert, now: datetime, before: Callable[[], None]) -> tuple[str, str, dict[str, str]]:
        text = render_telegram(alert, self.config)
        html_text = bool(_report(alert.event or {}))
        state, detail = self.session.send(self.config.chat_id, text, before, html_text, short_telegram(alert))
        return state, detail, {"channel": "telegram"}

    def close(self) -> None:
        self.session.close()


def open_channel(config: Config, secret: str, connector: Connect) -> MailChannel | TelegramChannel:
    if isinstance(config, TelegramConfig):
        session = telegram.Session(secret, config.timeout_seconds, tls_context(config))
        return TelegramChannel(session, config)
    return MailChannel(connector(config, secret), config)


@contextmanager
def _exclusive(ledger: Path) -> Iterator[None]:
    import fcntl  # POSIX host tool

    fd = os.open(ledger.with_name(ledger.name + ".lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OpsError("another techi-alert drain is running") from None
        yield
    finally:
        os.close(fd)


# ---------------------------------------------------------------------- commands
def _resolve(selection: list[str], ambiguous: list[Alert], flag: str) -> list[Alert]:
    """The ambiguous alerts named by ``--requeue`` / ``--acknowledge`` (an id or ``all``)."""
    if "all" in selection:
        return list(ambiguous)
    known = {alert.id: alert for alert in ambiguous}
    unknown = [item for item in selection if item not in known]
    if unknown:
        raise Refused(f"{flag}: not an ambiguous alert: {', '.join(unknown)}")
    return [known[item] for item in dict.fromkeys(selection)]


def drain(config: Config, outbox: Path, ledger_path: Path, *, execute: bool, now: datetime,
          connector: Connect = connect, out: Callable[[str], None] = print,
          requeue: list[str] | None = None, acknowledge: list[str] | None = None) -> int:  # fmt: skip
    requeue, acknowledge = requeue or [], acknowledge or []
    if not execute:
        ledger = Ledger.read(ledger_path)
        alerts = read_outbox(outbox)
        check_consistency(alerts, ledger)
        todo = plan(alerts, ledger, config, now)
        for alert in _resolve(acknowledge, todo.ambiguous, "--acknowledge"):
            out(f"DRY RUN: would record alert {alert.id} acknowledged (arrived; never sent again)")
        for alert in _resolve(requeue, todo.ambiguous, "--requeue"):
            out(f"DRY RUN: would record alert {alert.id} requeued (sent again by the next run)")
        for alert in todo.send:
            out(f"----- message for alert {alert.id} -----")
            out(render_telegram(alert, config) if isinstance(config, TelegramConfig)
                else render(alert, config, now).as_string().replace("\r\n", "\n").rstrip("\n"))  # fmt: skip
        out(f"DRY RUN: {dump_json(todo.summary())}")
        out("no connection opened, nothing written; add --execute to send")
        return _ambiguous_report(todo.ambiguous, out) or 0
    with _exclusive(ledger_path):
        ledger = Ledger.read(ledger_path)
        alerts = read_outbox(outbox)
        check_consistency(alerts, ledger)
        if requeue or acknowledge:  # an operator decision: new records only, nothing is sent here
            todo = plan(alerts, ledger, config, now)
            chosen_ack = _resolve(acknowledge, todo.ambiguous, "--acknowledge")
            chosen_req = _resolve(requeue, todo.ambiguous, "--requeue")
            if {a.id for a in chosen_ack} & {a.id for a in chosen_req}:
                raise Refused("an alert cannot be both acknowledged and requeued")
            for alert in chosen_ack:
                ledger.append(alert, "acknowledged", now)
                out(f"techi-alert: alert {alert.id} acknowledged by the operator")
            for alert in chosen_req:
                ledger.append(alert, "requeued", now)
                out(f"techi-alert: alert {alert.id} requeued by the operator")
        todo = plan(alerts, ledger, config, now)
        for alert in todo.expire:
            ledger.append(alert, "expired", now)
        for alert in todo.invalid:
            ledger.append(alert, "invalid", now)
        status, counts = 0, {"delivered": 0, "rejected": 0}
        if todo.send:
            password = read_password(config)
            try:
                channel = open_channel(config, password, connector)
            except OpsError:
                raise  # a refusal of our own (e.g. an unverified TLS context): exit 2
            except Exception as error:  # only the class / SMTP code is reported
                out(f"techi-alert: connection to the alert channel failed: {describe(error)}; "
                    f"{len(todo.send)} alert(s) stay pending")  # fmt: skip
                return _ambiguous_report(todo.ambiguous, out) or 1
            try:
                consecutive = 0
                for alert in todo.send:
                    state, detail, sent = channel.deliver(
                        alert, now, partial(ledger.append, alert, "sending", now)
                    )
                    ledger.append(alert, state, now, **({"error": detail} if detail else sent))
                    if state == "delivered":
                        counts["delivered"] += 1
                        consecutive = 0
                        continue
                    out(f"techi-alert: alert {alert.id} {state}: {detail}")
                    status = 1
                    if state == "rejected" or (state == "failed" and detail.startswith(PER_MESSAGE)):
                        counts["rejected"] += state == "rejected"
                        consecutive += 1
                        if consecutive < MAX_CONSECUTIVE_REJECTIONS:
                            continue  # a refusal of this message never blocks the next (4xx: pending, tried again)
                        out(f"techi-alert: {consecutive} consecutive refusals; stopping (check the "
                            "sender and recipient configuration)")  # fmt: skip
                    elif state == "uncertain":
                        todo.ambiguous.append(alert)
                    break  # transient, uncertain or too many rejections: the next run continues
            finally:
                channel.close()
        summary = {**todo.summary(), **counts}
        out(f"techi-alert drain: {json.dumps(summary, sort_keys=True)}")
        return _ambiguous_report(todo.ambiguous, out) or status


def _ambiguous_report(ambiguous: list[Alert], out: Callable[[str], None]) -> int:
    """EXIT_AMBIGUOUS (and one line naming them) while any alert's delivery is unknown, else 0."""
    if not ambiguous:
        return 0
    out(f"techi-alert: {len(ambiguous)} AMBIGUOUS alert(s) (delivery unknown, never retried "
        f"automatically): {' '.join(a.id for a in ambiguous)}. Check the mailbox or chat, then "
        "--acknowledge ID (arrived) or --requeue ID (did not) with --execute")  # fmt: skip
    return EXIT_AMBIGUOUS


def test_alert(
    outbox: Path, *, execute: bool, now: datetime, out: Callable[[str], None] = print
) -> int:
    """Append a synthetic alert; the caller has loaded the sender config first (BLOCKED without it)."""
    from deploy.techi_ops.monitor import OutboxNotifier

    event = {"ts": now.strftime(TS_FORMAT), "check": "test_alert", "from": "ok", "to": "ok",
             "detail": "operator test alert (techi-alert test-alert)", "test": True}  # fmt: skip
    if not execute:
        out(f"DRY RUN: would append to {outbox}: {json.dumps(event, sort_keys=True)}")
        return 0
    try:
        OutboxNotifier(outbox).send(event)
    except OSError as error:  # a full disk, or another writer holds the outbox
        raise OpsError(f"the test alert was not written ({type(error).__name__}); try again") from None
    out(f"test alert appended to {outbox}; the next `techi-alert drain --execute` delivers it")
    return 0


def telegram_chats(token_file: Path, out: Callable[[str], None] = print) -> int:
    config = TelegramConfig(chat_id=0, credential_file=token_file)
    try:
        session = telegram.Session(read_password(config), config.timeout_seconds, tls_context(config))
        try:
            found = session.chats()
        finally:
            session.close()
    except OpsError:
        raise
    except Exception as error:
        raise OpsError(f"Telegram is not reachable: {describe(error)}") from None
    for chat, kind in found:
        out(f"chat_id {chat} ({kind})")
    if not found:
        out("no chat yet: open the bot in Telegram, press Start, and run this again")
    return 0


def heartbeat(report: Path, max_age_minutes: float, now: datetime) -> tuple[int, dict[str, Any]]:
    """(exit status, sanitized info): 0 fresh, 2 stale / missing / unreadable."""
    info: dict[str, Any] = {"max_age_seconds": int(max_age_minutes * 60)}
    try:
        body = json.loads(report.read_text(encoding="utf-8"))
        generated = datetime.strptime(body["generated_at"], TS_FORMAT).replace(tzinfo=UTC)
        overall = body.get("status")
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError):
        return 2, {**info, "heartbeat": "missing"}
    age = (now - generated).total_seconds()
    info.update(
        age_seconds=int(age), overall=overall if overall in ("ok", "warn", "crit") else "unknown"
    )
    fresh = (
        -300 <= age <= max_age_minutes * 60
    )  # a report from the future (clock jump) is not fresh
    return (0, {**info, "heartbeat": "ok"}) if fresh else (2, {**info, "heartbeat": "stale"})


def main(argv: list[str] | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC),
         connector: Connect = connect) -> int:  # fmt: skip
    parser = argparse.ArgumentParser(prog="techi-alert", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = parser.add_subparsers(dest="action", required=True)
    d = sub.add_parser(
        "drain", help="send pending outbox alerts by Telegram or e-mail (dry run unless --execute)"
    )
    d.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    d.add_argument("--outbox", type=Path, default=DEFAULT_OUTBOX)
    d.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    d.add_argument("--execute", action="store_true")
    d.add_argument(
        "--requeue",
        action="append",
        default=[],
        metavar="ID|all",
        help="an ambiguous alert did NOT arrive: send it again (writes a new ledger record)",
    )
    d.add_argument(
        "--acknowledge",
        action="append",
        default=[],
        metavar="ID|all",
        help="an ambiguous alert DID arrive: never send it (writes a new ledger record)",
    )
    t = sub.add_parser("test-alert", help="append a synthetic test alert to the outbox")
    t.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    t.add_argument("--outbox", type=Path, default=DEFAULT_OUTBOX)
    t.add_argument("--execute", action="store_true")
    c = sub.add_parser("telegram-chats", help="set-up: ids of the chats that wrote to the bot")
    c.add_argument("--token-file", type=Path, required=True)
    h = sub.add_parser("heartbeat", help="exit 0 while the health-check report is fresh, else 2")
    h.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    h.add_argument("--max-age-minutes", type=float, default=15.0)
    h.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "drain":
            config = load_config(args.config)
            return drain(config, args.outbox, args.ledger, execute=args.execute, now=now(),
                         connector=connector, requeue=args.requeue,
                         acknowledge=args.acknowledge)  # fmt: skip
        if args.action == "test-alert":
            load_config(
                args.config
            )  # BLOCKED without a sender: no synthetic line before one exists
            return test_alert(args.outbox, execute=args.execute, now=now())
        if args.action == "telegram-chats":
            return telegram_chats(args.token_file)
        status, info = heartbeat(args.report, args.max_age_minutes, now())
        if args.json:
            print(json.dumps(info, sort_keys=True))
        else:
            age = f"{info['age_seconds']}s" if "age_seconds" in info else "-"
            print(
                f"HEARTBEAT {info['heartbeat'].upper()} age={age} overall={info.get('overall', '-')}"
            )
        return status
    except Blocked as error:
        print(f"techi-alert: BLOCKED: {error}", file=sys.stderr)
        return error.exit_code
    except OpsError as error:
        print(f"techi-alert: {'REFUSED' if isinstance(error, Refused) else 'FAILED'}: {error}",
              file=sys.stderr)  # fmt: skip
        return error.exit_code
