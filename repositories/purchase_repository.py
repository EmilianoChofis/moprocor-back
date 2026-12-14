"""Consultas de pedidos."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Literal, Optional, get_args

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import PurchaseRow
from utils import timez
from utils.query import ITEMS_PER_PAGE, count_of, offset_for, text_search

SEARCH_COLUMNS = (PurchaseRow.symbol, PurchaseRow.order_number, PurchaseRow.client,
                  PurchaseRow.arapack_lot, PurchaseRow.status)
CLOSED_STATUSES = ("COMPLETADO", "CANCELADO")

# Vistas de la lista de órdenes (los botones de filtro de la pantalla).
PurchaseView = Literal["activas", "retrasadas", "semana", "completadas", "canceladas", "todas"]
PURCHASE_VIEWS: tuple[str, ...] = get_args(PurchaseView)
# Las vistas de órdenes vivas se ordenan por la entrega más próxima; el resto, por recepción.
_BY_DELIVERY = {"activas", "retrasadas", "semana"}


def view_filter(view: str, now: datetime):
    """Condición de una vista. "Retrasadas" y "semana" se cuentan por día local, no por hora."""
    today = timez.local_midnight(timez.to_local(now).date())
    active = PurchaseRow.status.not_in(CLOSED_STATUSES)
    delivery = PurchaseRow.estimated_delivery_date
    if view == "activas":
        return active
    if view == "retrasadas":
        return and_(active, delivery < today)
    if view == "semana":
        return and_(active, delivery >= today, delivery < today + timedelta(days=8))
    if view == "completadas":
        return PurchaseRow.status == "COMPLETADO"
    if view == "canceladas":
        return PurchaseRow.status == "CANCELADO"
    return None


def _filtered(query: str, view: str, now: datetime):
    stmt = select(PurchaseRow)
    for condition in (text_search(query, SEARCH_COLUMNS), view_filter(view, now)):
        if condition is not None:
            stmt = stmt.where(condition)
    return stmt


class PurchaseRepository:
    @staticmethod
    async def get_all(db: AsyncSession) -> List[PurchaseRow]:
        stmt = select(PurchaseRow).order_by(PurchaseRow.receipt_date.desc())
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def get_by_arapack_lot(
        db: AsyncSession, arapack_lot: str, for_update: bool = False
    ) -> Optional[PurchaseRow]:
        stmt = select(PurchaseRow).where(PurchaseRow.arapack_lot == arapack_lot)
        if for_update:
            stmt = stmt.with_for_update()
        return await db.scalar(stmt)

    @staticmethod
    async def get_by_lots(db: AsyncSession, lots: List[str]) -> List[PurchaseRow]:
        if not lots:
            return []
        stmt = select(PurchaseRow).where(PurchaseRow.arapack_lot.in_(lots))
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def get_filtered(
        db: AsyncSession, query: str, page: int, view: str = "todas",
        now: Optional[datetime] = None,
    ) -> List[PurchaseRow]:
        if view in _BY_DELIVERY:
            order = (PurchaseRow.estimated_delivery_date.asc().nulls_last(),
                     PurchaseRow.receipt_date.desc())
        else:
            order = (PurchaseRow.receipt_date.desc(),)
        stmt = (
            _filtered(query, view, now or timez.now())
            .order_by(*order, PurchaseRow.created_at.desc())
            .offset(offset_for(page))
            .limit(ITEMS_PER_PAGE)
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def count(
        db: AsyncSession, query: str, view: str = "todas", now: Optional[datetime] = None
    ) -> int:
        stmt = count_of(_filtered(query, view, now or timez.now()))
        return await db.scalar(stmt) or 0

    @staticmethod
    async def counts(db: AsyncSession, query: str, now: Optional[datetime] = None) -> Dict[str, int]:
        """Cuántas órdenes hay en cada vista (respetando la búsqueda), en una sola consulta."""
        now = now or timez.now()
        columns = []
        for view in PURCHASE_VIEWS:
            condition = view_filter(view, now)
            count = func.count() if condition is None else func.count().filter(condition)
            columns.append(count.label(view))
        stmt = select(*columns).select_from(PurchaseRow)
        search = text_search(query, SEARCH_COLUMNS)
        if search is not None:
            stmt = stmt.where(search)
        return dict((await db.execute(stmt)).one()._mapping)

    @staticmethod
    async def last_by_symbol(db: AsyncSession, symbol: str) -> Optional[PurchaseRow]:
        """La orden más reciente (no cancelada) de una caja."""
        stmt = (
            select(PurchaseRow)
            .where(PurchaseRow.symbol == symbol, PurchaseRow.status != "CANCELADO")
            .order_by(PurchaseRow.receipt_date.desc(), PurchaseRow.created_at.desc())
            .limit(1)
        )
        return await db.scalar(stmt)

    @staticmethod
    async def recent_by_symbol(db: AsyncSession, symbol: str, limit: int) -> List[PurchaseRow]:
        """Las órdenes más recientes de una caja (incluye canceladas)."""
        stmt = (
            select(PurchaseRow)
            .where(PurchaseRow.symbol == symbol)
            .order_by(PurchaseRow.receipt_date.desc(), PurchaseRow.created_at.desc())
            .limit(limit)
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def numeric_lots(db: AsyncSession) -> List[int]:
        """Lotes que son solo dígitos (p. ej. 26014), como números."""
        stmt = select(PurchaseRow.arapack_lot).where(PurchaseRow.arapack_lot.regexp_match(r"^\d{1,12}$"))
        return [int(lot) for lot in (await db.scalars(stmt)).all()]

    @staticmethod
    async def get_null_delivery_dates(db: AsyncSession) -> List[PurchaseRow]:
        stmt = select(PurchaseRow).where(PurchaseRow.estimated_delivery_date.is_(None))
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def get_pending_production(db: AsyncSession) -> List[PurchaseRow]:
        """Pedidos abiertos a los que todavía les falta producción."""
        stmt = (
            select(PurchaseRow)
            .where(
                PurchaseRow.status.not_in(CLOSED_STATUSES),
                PurchaseRow.production_status.in_(("PENDIENTE", "PARCIAL")),
            )
            .order_by(PurchaseRow.estimated_delivery_date.asc().nulls_last(),
                      PurchaseRow.arapack_lot)
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def get_backorders(db: AsyncSession, now: datetime) -> List[PurchaseRow]:
        """Pedidos con fecha de entrega vencida y piezas sin embarcar."""
        stmt = (
            select(PurchaseRow)
            .where(
                PurchaseRow.status.not_in(CLOSED_STATUSES),
                PurchaseRow.estimated_delivery_date < now,
                PurchaseRow.missing_quantity > 0,
            )
            .order_by(PurchaseRow.estimated_delivery_date)
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def sum_between(db: AsyncSession, column, start: datetime, end: datetime) -> Decimal:
        """Suma ``column`` de los pedidos recibidos en [start, end), sin cancelados."""
        stmt = select(func.coalesce(func.sum(column), 0)).where(
            PurchaseRow.receipt_date >= start,
            PurchaseRow.receipt_date < end,
            PurchaseRow.status != "CANCELADO",
        )
        return Decimal(str(await db.scalar(stmt)))
