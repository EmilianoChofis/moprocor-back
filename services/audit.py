"""Bitácora de cambios: quién hizo qué y cuándo.

El registro se guarda en la misma transacción que el cambio: si el cambio se
deshace, su registro también.
"""

from typing import Any, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import AuditRow, UserRow
from models.user import AuditEntry


def record(
    db: AsyncSession, user: Optional[UserRow], action: str, entity: str, entity_id: Any,
    **details: Any,
) -> None:
    db.add(AuditRow(
        user_id=user.id if user else None,
        username=user.username if user else "sistema",
        action=action,
        entity=entity,
        entity_id=str(entity_id),
        details={k: _plain(v) for k, v in details.items()},
    ))


def _plain(value: Any) -> Any:
    """Valores que caben en JSON."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    return str(value)


async def recent(
    db: AsyncSession, limit: int, entity: Optional[str] = None, entity_id: Optional[str] = None
) -> List[AuditEntry]:
    stmt = select(AuditRow).order_by(AuditRow.at.desc(), AuditRow.id.desc()).limit(limit)
    if entity:
        stmt = stmt.where(AuditRow.entity == entity)
    if entity_id:
        stmt = stmt.where(AuditRow.entity_id == entity_id)
    return [AuditEntry.model_validate(r) for r in (await db.scalars(stmt)).all()]
