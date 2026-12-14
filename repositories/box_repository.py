"""Consultas de cajas."""

import uuid
from typing import Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import BOX_STATUSES, BoxRow
from utils.query import ITEMS_PER_PAGE, count_of, clean_query, offset_for, text_search

SEARCH_COLUMNS = (BoxRow.symbol, BoxRow.liner, BoxRow.flute, BoxRow.client, BoxRow.status,
                  BoxRow.type)


def _search(query: str):
    """Condición de búsqueda; el ECT es numérico y se busca por igualdad."""
    condition = text_search(query, SEARCH_COLUMNS)
    query = clean_query(query)
    if condition is not None and query.isdigit():
        condition = condition | (BoxRow.ect == int(query))
    return condition


def _filtered(query: str, status: Optional[str] = None):
    stmt = select(BoxRow)
    condition = _search(query)
    if condition is not None:
        stmt = stmt.where(condition)
    if status:
        stmt = stmt.where(BoxRow.status == status)
    return stmt


class BoxRepository:
    @staticmethod
    async def get_all(db: AsyncSession) -> List[BoxRow]:
        return list((await db.scalars(select(BoxRow).order_by(BoxRow.symbol))).all())

    @staticmethod
    async def get_by_symbol(db: AsyncSession, symbol: str) -> Optional[BoxRow]:
        return await db.scalar(select(BoxRow).where(BoxRow.symbol == symbol))

    @staticmethod
    async def get_by_symbols(db: AsyncSession, symbols: List[str]) -> List[BoxRow]:
        if not symbols:
            return []
        return list((await db.scalars(select(BoxRow).where(BoxRow.symbol.in_(symbols)))).all())

    @staticmethod
    async def get_by_id(db: AsyncSession, box_id: uuid.UUID) -> Optional[BoxRow]:
        return await db.get(BoxRow, box_id)

    @staticmethod
    async def get_filtered(
        db: AsyncSession, query: str, page: int, status: Optional[str] = None
    ) -> List[BoxRow]:
        stmt = (
            _filtered(query, status)
            .order_by(BoxRow.symbol)
            .offset(offset_for(page))
            .limit(ITEMS_PER_PAGE)
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def count(db: AsyncSession, query: str, status: Optional[str] = None) -> int:
        stmt = count_of(_filtered(query, status))
        return await db.scalar(stmt) or 0

    @staticmethod
    async def counts(db: AsyncSession, query: str) -> Dict[str, int]:
        """Cuántas cajas hay por estado (y en total) para la búsqueda, en una sola consulta."""
        columns = [func.count().label("todas")] + [
            func.count().filter(BoxRow.status == s).label(s) for s in BOX_STATUSES
        ]
        stmt = select(*columns).select_from(BoxRow)
        condition = _search(query)
        if condition is not None:
            stmt = stmt.where(condition)
        row = (await db.execute(stmt)).one()
        return dict(row._mapping)

    @staticmethod
    async def get_all_symbols(db: AsyncSession) -> List[str]:
        return list((await db.scalars(select(BoxRow.symbol).order_by(BoxRow.symbol))).all())
