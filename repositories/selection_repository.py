"""Consultas de rollos seleccionados y cajas comodín."""

import uuid
from typing import List

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import BoxWildcardRow, SelectedSheetRow


class SheetsSelectionRepository:
    @staticmethod
    async def get_ids(db: AsyncSession) -> List[uuid.UUID]:
        stmt = select(SelectedSheetRow.sheet_id).order_by(SelectedSheetRow.position)
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def replace(db: AsyncSession, sheet_ids: List[uuid.UUID]) -> None:
        await db.execute(delete(SelectedSheetRow))
        db.add_all(SelectedSheetRow(sheet_id=i, position=n) for n, i in enumerate(sheet_ids))
        await db.flush()


class BoxWildcardRepository:
    @staticmethod
    async def get_symbols(db: AsyncSession) -> List[str]:
        stmt = select(BoxWildcardRow.box_symbol).order_by(BoxWildcardRow.position)
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def replace(db: AsyncSession, symbols: List[str]) -> None:
        await db.execute(delete(BoxWildcardRow))
        db.add_all(BoxWildcardRow(box_symbol=s, position=n) for n, s in enumerate(symbols))
        await db.flush()
