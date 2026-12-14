"""Lógica de negocio de cajas."""

import uuid
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import BoxRow, UserRow
from models.box import Box, BoxFields
from models.common import Page
from repositories.box_repository import BoxRepository
from services import audit, file_storage


def _duplicated(symbol: str) -> HTTPException:
    return HTTPException(status_code=409, detail=f"Ya existe una caja con el símbolo {symbol}")


class BoxService:
    @staticmethod
    async def _by_symbol(db: AsyncSession, symbol: str) -> BoxRow:
        box = await BoxRepository.get_by_symbol(db, symbol)
        if not box:
            raise HTTPException(status_code=404, detail=f"No se encontró la caja {symbol}")
        return box

    @staticmethod
    async def _by_id(db: AsyncSession, box_id: uuid.UUID) -> BoxRow:
        box = await BoxRepository.get_by_id(db, box_id)
        if not box:
            raise HTTPException(status_code=404, detail="Caja no encontrada")
        return box

    @staticmethod
    async def get_box_by_symbol(db: AsyncSession, symbol: str) -> Box:
        return Box.from_row(await BoxService._by_symbol(db, symbol))

    @staticmethod
    async def get_box(db: AsyncSession, box_id: uuid.UUID) -> Box:
        return Box.from_row(await BoxService._by_id(db, box_id))

    @staticmethod
    async def create_box(
        db: AsyncSession, user: UserRow, fields: BoxFields, pdf: Optional[bytes]
    ) -> Box:
        if await BoxRepository.get_by_symbol(db, fields.symbol):
            raise _duplicated(fields.symbol)
        box = BoxRow(**fields.columns())
        db.add(box)
        try:
            await db.flush()
        except IntegrityError:
            raise _duplicated(fields.symbol) from None
        if pdf:
            box.pdf_link = await file_storage.store_pdf(db, box.id, pdf)
        audit.record(db, user, "crear", "caja", box.id, symbol=box.symbol)
        return Box.from_row(box)

    @staticmethod
    async def list_boxes(
        db: AsyncSession, query: str, page: int, page_size: int, status: Optional[str] = None
    ) -> Page[Box]:
        rows = await BoxRepository.get_filtered(db, query, page, status, page_size)
        total = await BoxRepository.count(db, query, status)
        return Page.of([Box.from_row(b) for b in rows], total, page, page_size)

    @staticmethod
    async def get_counts(db: AsyncSession, query: str) -> Dict[str, int]:
        return await BoxRepository.counts(db, query)

    @staticmethod
    async def get_all_symbols(db: AsyncSession) -> List[str]:
        return await BoxRepository.get_all_symbols(db)

    @staticmethod
    async def update_box(
        db: AsyncSession, user: UserRow, box_id: uuid.UUID, fields: BoxFields,
        pdf: Optional[bytes],
    ) -> Box:
        box = await BoxService._by_id(db, box_id)
        old_symbol = box.symbol
        if fields.symbol != old_symbol and await BoxRepository.get_by_symbol(db, fields.symbol):
            raise _duplicated(fields.symbol)

        changes = {k: v for k, v in fields.columns().items() if getattr(box, k) != v}
        for key, value in changes.items():
            setattr(box, key, value)
        if pdf:
            box.pdf_link = await file_storage.store_pdf(db, box.id, pdf)
        try:
            # Si cambió el símbolo, PostgreSQL lo propaga a pedidos, láminas y
            # comodines (ON UPDATE CASCADE) dentro de esta misma transacción.
            await db.flush()
        except IntegrityError:
            raise _duplicated(fields.symbol) from None
        audit.record(db, user, "editar", "caja", box.id, symbol=box.symbol,
                     changes=sorted(changes), pdf=bool(pdf),
                     **({"old_symbol": old_symbol} if old_symbol != box.symbol else {}))
        return Box.from_row(box)

    @staticmethod
    async def change_status(
        db: AsyncSession, user: UserRow, box_id: uuid.UUID, status: str
    ) -> Box:
        box = await BoxService._by_id(db, box_id)
        previous, box.status = box.status, status
        audit.record(db, user, "cambiar_estado", "caja", box.id, symbol=box.symbol,
                     before=previous, after=status)
        return Box.from_row(box)
