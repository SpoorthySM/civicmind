"""Writing to the append-only audit log.

Every state-changing action and every failed or refused access goes through
``record``. The entry is added to the caller's session so it commits (or rolls
back) together with the change it describes; ``record_now`` commits on its own
for events with no accompanying change, such as a failed login.
"""

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog, User


def record(
    db: Session,
    action: str,
    *,
    actor: User | None = None,
    entity_type: str | None = None,
    entity_id: Any = None,
    outcome: str = "success",
    client_ip: str | None = None,
    details: dict | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_user_id=actor.id if actor else None,
        actor_role=actor.role.value if actor else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        outcome=outcome,
        client_ip=client_ip,
        details=details or {},
    )
    db.add(entry)
    return entry


def record_now(db: Session, action: str, **kwargs: Any) -> None:
    record(db, action, **kwargs)
    db.commit()
