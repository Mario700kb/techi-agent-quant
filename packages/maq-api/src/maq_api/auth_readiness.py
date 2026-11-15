"""Is operator authentication ready for ``serve --behind-proxy``? (D-42, ADR-0015 §6)

Ready means (D-42 "an admin exists"): the schema has the operator tables (migration 0004), at
least one active admin exists that has completed TOTP enrolment **or** is still inside its 24 h
enrolment window (the bootstrap: the api must run so the operator can enrol from the admin
network), and the credential store is available. An admin whose window lapsed without
enrolment does not count (host `reset-mfa`). Anything else refuses the proxied mode.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, inspect, or_, select

from maq_api.db.models import Operator
from maq_api.settings import ApiSettings


def auth_ready(settings: ApiSettings) -> tuple[bool, str]:
    from maq_api.db.session import Database

    database = Database(settings.database_url)
    try:
        if "operators" not in inspect(database.engine).get_table_names():
            return (
                False,
                "operator authentication is not set up (no operators table; run migrations)",
            )
        with database.session() as session:
            enrolled = session.scalar(
                select(func.count())
                .select_from(Operator)
                .where(
                    Operator.disabled_at.is_(None),
                    or_(
                        Operator.totp_enabled_at.is_not(None),
                        Operator.enrolment_expires_at > datetime.now(UTC),
                    ),
                )
            )
        if not enrolled:
            return False, (
                "no admin that is enrolled or inside its enrolment window exists "
                "(maq-api admin create / reset-mfa)"
            )
    except Exception as error:  # an unreachable DB must refuse, never pass
        return False, f"operator check failed: {type(error).__name__}"
    finally:
        database.dispose()
    from maq_api.security.kek import kek_status

    status = kek_status(settings)
    if not status.available:
        return False, f"credential store unavailable: {status.reason}"
    return True, "ready"
