from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.models.domain import AuditLog


def record_audit(
    db: Session,
    action: str,
    resource_type: str,
    user_id: str | None = None,
    actor_id: str | None = None,
    resource_id: str | None = None,
    ip_address: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        user_id=user_id,
        actor_id=actor_id or user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip_address=ip_address,
        details_json=json.dumps(details or {}),
    )
    db.add(entry)
    db.commit()
    return entry
