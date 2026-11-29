"""Audit-trail writer. Callers commit the surrounding transaction."""

from __future__ import annotations

import ipaddress
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import request_id_ctx
from app.models.enums import ActorType
from app.models.system import AuditLog
from app.models.user import User


def record(
    db: Session,
    action: str,
    *,
    actor: User | None = None,
    entity_type: str | None = None,
    entity_id: object | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuditLog:
    ip: str | None = None
    if ip_address:
        try:
            ip = str(ipaddress.ip_address(ip_address))
        except ValueError:
            ip = None
    entry = AuditLog(
        actor_type=ActorType.USER if actor else ActorType.SYSTEM,
        actor_user_id=actor.id if actor else None,
        action=action,
        entity_type=entity_type,
        entity_id=None if entity_id is None else str(entity_id),
        details=details or {},
        ip_address=ip,
        user_agent=(user_agent or "")[:512] or None,
        request_id=request_id_ctx.get(),
    )
    db.add(entry)
    return entry
