"""Lógica de negocio de pedidos (órdenes de compra)."""

from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import PurchaseRow, ShipmentRow, UserRow
from models.purchase import (
    DeliveryDate, Purchase, PurchaseCreate, production_status_for, recalculate,
)
from repositories.box_repository import BoxRepository
from repositories.purchase_repository import PurchaseRepository
from services import audit
from services.program_planning_service import ProgramPlanningService
from utils import timez
from utils.query import total_pages

CLOSED = ("COMPLETADO", "CANCELADO")


def _month_range(now: datetime) -> tuple[datetime, datetime]:
    """Inicio del mes local y del siguiente."""
    now = timez.to_local(now)
    start = datetime(now.year, now.month, 1, tzinfo=timez.TZ)
    end = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=timez.TZ)
    return start, end


def _refresh_shipping_status(purchase: PurchaseRow) -> None:
    """ABIERTO sin embarques, PARCIAL con embarques, COMPLETADO si se embarcó todo."""
    if purchase.status == "CANCELADO":
        return
    if purchase.missing_quantity <= 0 and purchase.shipments and all(
        s.finish_shipping_date for s in purchase.shipments
    ):
        purchase.status = "COMPLETADO"
    elif purchase.shipments:
        purchase.status = "PARCIAL"
    else:
        purchase.status = "ABIERTO"


def _many(rows) -> List[Purchase]:
    return [Purchase.from_row(r) for r in rows]


def _duplicated(lot: str) -> HTTPException:
    return HTTPException(status_code=409, detail=f"Ya existe un pedido con el lote {lot}")


class PurchaseService:
    @staticmethod
    async def get_all_purchases(db: AsyncSession) -> List[Purchase]:
        return _many(await PurchaseRepository.get_all(db))

    @staticmethod
    async def _get(db: AsyncSession, arapack_lot: str, for_update: bool = False) -> PurchaseRow:
        purchase = await PurchaseRepository.get_by_arapack_lot(db, arapack_lot, for_update)
        if not purchase:
            raise HTTPException(status_code=404, detail="Pedido no encontrado")
        return purchase

    @staticmethod
    async def get_purchase_by_arapack_lot(db: AsyncSession, arapack_lot: str) -> Purchase:
        return Purchase.from_row(await PurchaseService._get(db, arapack_lot))

    @staticmethod
    async def get_filtered_purchases(
        db: AsyncSession, query: str, page: int, view: str = "todas"
    ) -> List[Purchase]:
        return _many(await PurchaseRepository.get_filtered(db, query, page, view))

    @staticmethod
    async def get_pending_production(db: AsyncSession) -> List[Purchase]:
        return _many(await PurchaseRepository.get_pending_production(db))

    @staticmethod
    async def get_pages(db: AsyncSession, query: str, view: str = "todas") -> int:
        return total_pages(await PurchaseRepository.count(db, query, view))

    @staticmethod
    async def get_counts(db: AsyncSession, query: str) -> Dict[str, int]:
        return await PurchaseRepository.counts(db, query)

    @staticmethod
    async def next_lot(db: AsyncSession, now: Optional[datetime] = None) -> Optional[str]:
        """Siguiente lote sugerido: el mayor lote numérico + 1.

        Si hay lotes que empiezan con los dos dígitos del año actual (26xxx en 2026),
        se sigue esa serie; así, en enero arranca la serie del año nuevo (27001).
        """
        lots = await PurchaseRepository.numeric_lots(db)
        if not lots:
            return None
        yy = f"{(now or timez.now()).year % 100:02d}"
        this_year = [lot for lot in lots if str(lot).startswith(yy) and len(str(lot)) >= 4]
        if this_year:
            return str(max(this_year) + 1)
        width = max(len(str(lot)) for lot in lots)
        if width >= 4 and all(len(str(lot)) == width for lot in lots):
            return f"{yy}{1:0{width - 2}d}"
        return str(max(lots) + 1)

    @staticmethod
    async def recent_by_symbol(db: AsyncSession, symbol: str, limit: int = 3) -> List[Purchase]:
        return _many(await PurchaseRepository.recent_by_symbol(db, symbol, limit))

    @staticmethod
    async def order_defaults(db: AsyncSession, symbol: str) -> dict:
        """Lo que se sugiere al capturar una orden de esta caja: su última orden y el siguiente lote."""
        last = await PurchaseRepository.last_by_symbol(db, symbol) if symbol else None
        return {
            "next_lot": await PurchaseService.next_lot(db),
            "last_order": (
                {
                    "order_number": last.order_number,
                    "arapack_lot": last.arapack_lot,
                    "receipt_date": timez.to_local(last.receipt_date),
                    "quantity": last.quantity,
                    "unit_cost": float(last.unit_cost),
                }
                if last
                else None
            ),
        }

    @staticmethod
    async def create_purchase(db: AsyncSession, user: UserRow, data: PurchaseCreate) -> Purchase:
        if await PurchaseRepository.get_by_arapack_lot(db, data.arapack_lot):
            raise _duplicated(data.arapack_lot)
        box = await BoxRepository.get_by_symbol(db, data.symbol)
        if not box:
            raise HTTPException(
                status_code=422,
                detail=f"No existe la caja {data.symbol}. Regístrala antes de capturar el pedido.",
            )

        purchase = PurchaseRow(
            **data.model_dump(),
            missing_quantity=data.quantity,
            produced_quantity=0,
            status="ABIERTO",
            production_status="PENDIENTE",
            shipments=[],
        )
        # Las características de fabricación salen del catálogo de cajas.
        purchase.ect, purchase.flute, purchase.liner = box.ect, box.flute, box.liner
        if not purchase.weight and box.weight:
            purchase.weight = box.weight
        recalculate(purchase)
        db.add(purchase)
        try:
            await db.flush()
        except IntegrityError:
            raise _duplicated(data.arapack_lot) from None
        audit.record(db, user, "crear", "pedido", purchase.arapack_lot,
                     symbol=purchase.symbol, quantity=purchase.quantity)
        return Purchase.from_row(purchase)

    @staticmethod
    async def update_delivery_info(
        db: AsyncSession, user: UserRow, arapack_lot: str,
        new_delivery_date: Optional[datetime], new_quantity: Optional[int],
    ) -> Purchase:
        purchase = await PurchaseService._get(db, arapack_lot, for_update=True)
        if purchase.status in CLOSED:
            raise HTTPException(status_code=409, detail="El pedido ya está cerrado")
        if new_delivery_date is None and new_quantity is None:
            raise HTTPException(status_code=422, detail="Indica la nueva fecha o la nueva cantidad")

        before = {"fecha": purchase.estimated_delivery_date, "cantidad": purchase.quantity}
        if new_delivery_date is not None:
            purchase.estimated_delivery_date = timez.to_local(new_delivery_date)

        if new_quantity is not None:
            shipped = purchase.quantity - purchase.missing_quantity
            minimum = max(shipped, purchase.produced_quantity)
            if new_quantity < minimum or new_quantity <= 0:
                raise HTTPException(
                    status_code=422,
                    detail=f"La cantidad no puede ser menor a lo ya producido o embarcado ({minimum})",
                )
            purchase.missing_quantity = new_quantity - shipped
            purchase.quantity = new_quantity
            purchase.production_status = production_status_for(
                purchase.produced_quantity, new_quantity
            )

        recalculate(purchase)
        _refresh_shipping_status(purchase)
        await db.flush()
        await ProgramPlanningService.mark_stale_for_order(db, arapack_lot)
        audit.record(db, user, "cambiar_entrega", "pedido", arapack_lot, before=before,
                     after={"fecha": purchase.estimated_delivery_date,
                            "cantidad": purchase.quantity})
        return Purchase.from_row(purchase)

    @staticmethod
    async def get_null_delivery_dates(db: AsyncSession) -> List[Purchase]:
        return _many(await PurchaseRepository.get_null_delivery_dates(db))

    @staticmethod
    async def create_shipping(
        db: AsyncSession, user: UserRow, arapack_lot: str, shipping: DeliveryDate
    ) -> Purchase:
        purchase = await PurchaseService._get(db, arapack_lot, for_update=True)
        if purchase.status in CLOSED:
            raise HTTPException(status_code=409, detail="El pedido ya está cerrado")
        if shipping.quantity > purchase.missing_quantity:
            raise HTTPException(
                status_code=422,
                detail=f"Solo faltan {purchase.missing_quantity} piezas por embarcar",
            )
        purchase.shipments.append(ShipmentRow(
            position=len(purchase.shipments),
            **shipping.model_dump(),
        ))
        purchase.missing_quantity -= shipping.quantity
        recalculate(purchase)
        _refresh_shipping_status(purchase)
        await db.flush()
        audit.record(db, user, "embarque", "pedido", arapack_lot, quantity=shipping.quantity)
        return Purchase.from_row(purchase)

    @staticmethod
    async def complete_shipping(
        db: AsyncSession, user: UserRow, arapack_lot: str, index: int
    ) -> Purchase:
        purchase = await PurchaseService._get(db, arapack_lot, for_update=True)
        if index < 0 or index >= len(purchase.shipments):
            raise HTTPException(status_code=422, detail="Embarque inválido")
        shipment = purchase.shipments[index]
        if shipment.finish_shipping_date is None:
            shipment.finish_shipping_date = timez.now()
        _refresh_shipping_status(purchase)
        await db.flush()
        audit.record(db, user, "embarque_entregado", "pedido", arapack_lot, index=index)
        return Purchase.from_row(purchase)

    @staticmethod
    async def get_monthly_invoice(db: AsyncSession, now: Optional[datetime] = None) -> float:
        start, end = _month_range(now or timez.now())
        total = await PurchaseRepository.sum_between(db, PurchaseRow.total_invoice, start, end)
        return float(total.quantize(Decimal("0.01")))

    @staticmethod
    async def get_monthly_kilograms(db: AsyncSession, now: Optional[datetime] = None) -> float:
        start, end = _month_range(now or timez.now())
        total = await PurchaseRepository.sum_between(db, PurchaseRow.total_kilograms, start, end)
        return round(float(total), 3)

    @staticmethod
    async def get_backorders(db: AsyncSession, now: Optional[datetime] = None) -> List[dict]:
        now = now or timez.now()
        return [
            {
                "arapack_lot": p.arapack_lot,
                "estimated_delivery_date": timez.to_local(p.estimated_delivery_date),
                "quantity": p.quantity,
                "missing_quantity": p.missing_quantity,
                "delivery_delay_days": (now - p.estimated_delivery_date).days,
            }
            for p in await PurchaseRepository.get_backorders(db, now)
        ]

    @staticmethod
    async def change_status(
        db: AsyncSession, user: UserRow, arapack_lot: str, new_status: str
    ) -> Purchase:
        purchase = await PurchaseService._get(db, arapack_lot, for_update=True)
        if purchase.status == "CANCELADO" and new_status != "CANCELADO":
            raise HTTPException(status_code=409, detail="Un pedido cancelado no se puede reabrir")
        previous, purchase.status = purchase.status, new_status
        await db.flush()
        if new_status == "CANCELADO":
            await ProgramPlanningService.mark_stale_for_order(db, arapack_lot)
        audit.record(db, user, "cambiar_estado", "pedido", arapack_lot,
                     before=previous, after=new_status)
        return Purchase.from_row(purchase)
