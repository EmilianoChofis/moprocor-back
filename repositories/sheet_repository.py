"""Consultas de láminas."""

import uuid
from typing import Dict, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import SheetBoxRow, SheetRow
from utils.query import ITEMS_PER_PAGE, count_of, clean_query, like_pattern, offset_for

NUMERIC_COLUMNS = (SheetRow.roll_width, SheetRow.p1, SheetRow.p2, SheetRow.p3, SheetRow.grams,
                   SheetRow.speed)


def _search(query: str):
    query = clean_query(query)
    if not query:
        return None
    pattern = like_pattern(query)
    conditions = [
        SheetRow.description.ilike(pattern, escape="\\"),
        SheetRow.id.in_(
            select(SheetBoxRow.sheet_id).where(SheetBoxRow.box_symbol.ilike(pattern, escape="\\"))
        ),
    ]
    if query.isdigit():
        number = int(query)
        conditions += [column == number for column in NUMERIC_COLUMNS]
        conditions.append(SheetRow.ect.any(number))
    return or_(*conditions)


def _filtered(query: str, active: Optional[bool] = None):
    stmt = select(SheetRow)
    condition = _search(query)
    if condition is not None:
        stmt = stmt.where(condition)
    if active is not None:
        stmt = stmt.where(SheetRow.status == active)
    return stmt


class SheetRepository:
    @staticmethod
    async def get_all(db: AsyncSession, active_only: bool = False) -> List[SheetRow]:
        stmt = select(SheetRow).order_by(SheetRow.roll_width, SheetRow.created_at)
        if active_only:
            stmt = stmt.where(SheetRow.status.is_(True))
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def get_by_id(db: AsyncSession, sheet_id: uuid.UUID) -> Optional[SheetRow]:
        return await db.get(SheetRow, sheet_id)

    @staticmethod
    async def get_by_ids(db: AsyncSession, sheet_ids: List[uuid.UUID]) -> List[SheetRow]:
        if not sheet_ids:
            return []
        return list((await db.scalars(select(SheetRow).where(SheetRow.id.in_(sheet_ids)))).all())

    @staticmethod
    async def get_filtered(
        db: AsyncSession, query: str, page: int, active: Optional[bool] = None,
        page_size: int = ITEMS_PER_PAGE,
    ) -> List[SheetRow]:
        stmt = (
            _filtered(query, active)
            .order_by(SheetRow.roll_width, SheetRow.created_at)
            .offset(offset_for(page, page_size))
            .limit(page_size)
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def count(db: AsyncSession, query: str, active: Optional[bool] = None) -> int:
        return await db.scalar(count_of(_filtered(query, active))) or 0

    @staticmethod
    async def counts(db: AsyncSession, query: str) -> Dict[str, int]:
        stmt = select(
            func.count().label("todos"),
            func.count().filter(SheetRow.status.is_(True)).label("activos"),
            func.count().filter(SheetRow.status.is_(False)).label("inactivos"),
        ).select_from(SheetRow)
        condition = _search(query)
        if condition is not None:
            stmt = stmt.where(condition)
        return dict((await db.execute(stmt)).one()._mapping)
