"""Lógica de negocio de pedidos (órdenes de compra)."""

from datetime import datetime
from typing import Dict, List, Optional

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from models.purchase import DeliveryDate, Purchase, PurchaseCreate, PurchaseStatus
from repositories.box_repository import BoxRepository
from repositories.purchase_repository import PurchaseRepository
from services.program_planning_service import ProgramPlanningService
from utils.query import total_pages


def _month_range(now: datetime) -> tuple[datetime, datetime]:
    start = datetime(now.year, now.month, 1)
    end = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1)
    return start, end


def _refresh_shipping_status(purchase: Purchase) -> None:
    """ABIERTO sin embarques, PARCIAL con embarques, COMPLETADO si se embarcó todo."""
    if purchase.status == "CANCELADO":
        return
    if purchase.missing_quantity <= 0 and purchase.delivery_dates and all(
        d.finish_shipping_date for d in purchase.delivery_dates
    ):
        purchase.status = "COMPLETADO"
    elif purchase.delivery_dates:
        purchase.status = "PARCIAL"
    else:
        purchase.status = "ABIERTO"


class PurchaseService:
    @staticmethod
    async def get_all_purchases() -> List[Purchase]:
        return await PurchaseRepository.get_all()

    @staticmethod
    async def get_purchase_by_arapack_lot(arapack_lot: str) -> Purchase:
        purchase = await PurchaseRepository.get_by_arapack_lot(arapack_lot)
        if not purchase:
            raise HTTPException(status_code=404, detail="Pedido no encontrado")
        return purchase

    @staticmethod
    async def get_filtered_purchases(query: str, page: int, view: str = "todas") -> List[Purchase]:
        return await PurchaseRepository.get_filtered(query, page, view)

    @staticmethod
    async def get_pending_production() -> List[Purchase]:
        return await PurchaseRepository.get_pending_production()

    @staticmethod
    async def get_pages(query: str, view: str = "todas") -> int:
        return total_pages(await PurchaseRepository.count(query, view))

    @staticmethod
    async def get_counts(query: str) -> Dict[str, int]:
        return await PurchaseRepository.counts(query)

    @staticmethod
    async def next_lot(now: Optional[datetime] = None) -> Optional[str]:
        """Siguiente lote sugerido: el mayor lote numérico + 1.

        Si hay lotes que empiezan con los dos dígitos del año actual (26xxx en 2026),
        se sigue esa serie; así, en enero arranca la serie del año nuevo (27001).
        """
        lots = await PurchaseRepository.numeric_lots()
        if not lots:
            return None
        yy = f"{(now or datetime.now()).year % 100:02d}"
        this_year = [lot for lot in lots if str(lot).startswith(yy) and len(str(lot)) >= 4]
        if this_year:
            return str(max(this_year) + 1)
        width = max(len(str(lot)) for lot in lots)
        if width >= 4 and all(len(str(lot)) == width for lot in lots):
            return f"{yy}{1:0{width - 2}d}"
        return str(max(lots) + 1)

    @staticmethod
    async def recent_by_symbol(symbol: str, limit: int = 3) -> List[Purchase]:
        return await PurchaseRepository.recent_by_symbol(symbol, limit)

    @staticmethod
    async def order_defaults(symbol: str) -> dict:
        """Lo que se sugiere al capturar una orden de esta caja: su última orden y el siguiente lote."""
        last = await PurchaseRepository.last_by_symbol(symbol) if symbol else None
        return {
            "next_lot": await PurchaseService.next_lot(),
            "last_order": (
                {
                    "order_number": last.order_number,
                    "arapack_lot": last.arapack_lot,
                    "receipt_date": last.receipt_date,
                    "quantity": last.quantity,
                    "unit_cost": last.unit_cost,
                }
                if last
                else None
            ),
        }

    @staticmethod
    async def create_purchase(data: PurchaseCreate) -> Purchase:
        if await PurchaseRepository.get_by_arapack_lot(data.arapack_lot):
            raise HTTPException(
                status_code=409, detail=f"Ya existe un pedido con el lote {data.arapack_lot}"
            )
        box = await BoxRepository.get_by_symbol(data.symbol)
        if not box:
            raise HTTPException(
                status_code=422,
                detail=f"No existe la caja {data.symbol}. Regístrala antes de capturar el pedido.",
            )

        purchase = Purchase(**data.model_dump(), missing_quantity=data.quantity)
        # Las características de fabricación salen del catálogo de cajas.
        purchase.ect = box.ect
        purchase.flute = box.flute
        purchase.liner = box.liner
        if not purchase.weight and box.weight:
            purchase.weight = box.weight
        purchase.recalculate()
        try:
            return await PurchaseRepository.create(purchase)
        except DuplicateKeyError:
            raise HTTPException(
                status_code=409, detail=f"Ya existe un pedido con el lote {data.arapack_lot}"
            ) from None

    @staticmethod
    async def update_delivery_info(
        arapack_lot: str, new_delivery_date: Optional[datetime], new_quantity: Optional[int]
    ) -> Purchase:
        purchase = await PurchaseService.get_purchase_by_arapack_lot(arapack_lot)
        if purchase.status in ("COMPLETADO", "CANCELADO"):
            raise HTTPException(status_code=409, detail="El pedido ya está cerrado")
        if new_delivery_date is None and new_quantity is None:
            raise HTTPException(status_code=422, detail="Indica la nueva fecha o la nueva cantidad")

        if new_delivery_date is not None:
            purchase.estimated_delivery_date = new_delivery_date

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
            if purchase.produced_quantity >= new_quantity:
                purchase.production_status = "PRODUCIDO"
            elif purchase.produced_quantity > 0:
                purchase.production_status = "PARCIAL"

        purchase.recalculate()
        _refresh_shipping_status(purchase)
        await purchase.save()
        await ProgramPlanningService.mark_stale_for_order(arapack_lot)
        return purchase

    @staticmethod
    async def get_null_delivery_dates() -> List[Purchase]:
        return await PurchaseRepository.get_null_delivery_dates()

    @staticmethod
    async def create_shipping(arapack_lot: str, shipping: DeliveryDate) -> Purchase:
        purchase = await PurchaseService.get_purchase_by_arapack_lot(arapack_lot)
        if purchase.status in ("COMPLETADO", "CANCELADO"):
            raise HTTPException(status_code=409, detail="El pedido ya está cerrado")
        if shipping.quantity > purchase.missing_quantity:
            raise HTTPException(
                status_code=422,
                detail=f"Solo faltan {purchase.missing_quantity} piezas por embarcar",
            )
        purchase.delivery_dates.append(shipping)
        purchase.missing_quantity -= shipping.quantity
        purchase.recalculate()
        _refresh_shipping_status(purchase)
        await purchase.save()
        return purchase

    @staticmethod
    async def complete_shipping(arapack_lot: str, index: int) -> Purchase:
        purchase = await PurchaseService.get_purchase_by_arapack_lot(arapack_lot)
        if index < 0 or index >= len(purchase.delivery_dates):
            raise HTTPException(status_code=422, detail="Embarque inválido")
        if purchase.delivery_dates[index].finish_shipping_date is None:
            purchase.delivery_dates[index].finish_shipping_date = datetime.now()
        _refresh_shipping_status(purchase)
        await purchase.save()
        return purchase

    @staticmethod
    async def get_monthly_invoice(now: Optional[datetime] = None) -> float:
        start, end = _month_range(now or datetime.now())
        return round(await PurchaseRepository.sum_between("total_invoice", start, end), 2)

    @staticmethod
    async def get_monthly_kilograms(now: Optional[datetime] = None) -> float:
        start, end = _month_range(now or datetime.now())
        return round(await PurchaseRepository.sum_between("total_kilograms", start, end), 3)

    @staticmethod
    async def get_backorders(now: Optional[datetime] = None) -> List[dict]:
        now = now or datetime.now()
        return [
            {
                "arapack_lot": p.arapack_lot,
                "estimated_delivery_date": p.estimated_delivery_date,
                "quantity": p.quantity,
                "missing_quantity": p.missing_quantity,
                "delivery_delay_days": (now - p.estimated_delivery_date).days,
            }
            for p in await PurchaseRepository.get_backorders(now)
        ]

    @staticmethod
    async def change_status(arapack_lot: str, new_status: PurchaseStatus) -> Purchase:
        purchase = await PurchaseService.get_purchase_by_arapack_lot(arapack_lot)
        if purchase.status == "CANCELADO" and new_status != "CANCELADO":
            raise HTTPException(status_code=409, detail="Un pedido cancelado no se puede reabrir")
        purchase.status = new_status
        await purchase.save()
        if new_status == "CANCELADO":
            await ProgramPlanningService.mark_stale_for_order(arapack_lot)
        return purchase
