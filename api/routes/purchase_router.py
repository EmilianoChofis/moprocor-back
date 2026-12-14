"""Rutas de órdenes de compra (pedidos): /v1/orders. Cada orden se identifica por su lote."""

from typing import Dict, List, Optional

from fastapi import APIRouter, Path, Query, status
from pydantic import BaseModel, Field

from api.deps import Editor
from api.routes.params import PAGE, PAGE_SIZE, SEARCH
from config.database import Session
from models.common import LocalDateTime, Money, Page
from models.program_planning import OrderRun
from models.purchase import DeliveryDate, Purchase, PurchaseCreate, PurchaseStatus
from repositories.purchase_repository import PurchaseView
from services.program_planning_service import ProgramPlanningService
from services.purchase_service import PurchaseService

router = APIRouter()

LOT = Path(min_length=1, max_length=40, description="Lote Arapack de la orden")
SYMBOL = Query(min_length=1, max_length=120)


class OrderUpdate(BaseModel):
    """Nueva fecha de entrega y/o nueva cantidad (al menos una)."""

    estimated_delivery_date: Optional[LocalDateTime] = None
    quantity: Optional[int] = Field(default=None, gt=0)


class StatusChange(BaseModel):
    status: PurchaseStatus


class LastOrder(BaseModel):
    order_number: str
    arapack_lot: str
    receipt_date: Optional[LocalDateTime] = None
    quantity: int
    unit_cost: float


class OrderDefaults(BaseModel):
    next_lot: Optional[str] = None
    last_order: Optional[LastOrder] = None


class RecentOrder(BaseModel):
    order_number: str
    arapack_lot: str
    receipt_date: Optional[LocalDateTime] = None
    quantity: int
    status: PurchaseStatus


class Backorder(BaseModel):
    arapack_lot: str
    estimated_delivery_date: Optional[LocalDateTime] = None
    quantity: int = 0
    missing_quantity: int = 0
    delivery_delay_days: int = 0


class MonthStats(BaseModel):
    year: int
    month: int
    invoice: Money = Field(description="Facturación con IVA de las órdenes recibidas en el mes")
    kilograms: float


# ------------------------------------------------------------------ consultas


@router.get("", response_model=Page[Purchase])
async def list_orders(
    db: Session,
    q: str = SEARCH,
    page: int = PAGE,
    page_size: int = PAGE_SIZE,
    view: PurchaseView = "todas",
):
    """Órdenes por vista (activas, retrasadas, semana, completadas, canceladas, todas).

    Las vistas de órdenes vivas van por la entrega más próxima; el resto, por recepción.
    """
    return await PurchaseService.list_purchases(db, q, page, page_size, view)


@router.get("/counts", response_model=Dict[str, int])
async def counts(db: Session, q: str = SEARCH):
    """Cuántas órdenes hay en cada vista (respetando la búsqueda)."""
    return await PurchaseService.get_counts(db, q)


@router.get("/defaults", response_model=OrderDefaults)
async def defaults(db: Session, symbol: str = Query("", max_length=120)):
    """Sugerencias para capturar una orden: siguiente lote y la última orden de la caja."""
    return await PurchaseService.order_defaults(db, symbol)


@router.get("/recent", response_model=List[RecentOrder])
async def recent(db: Session, symbol: str = SYMBOL, limit: int = Query(3, ge=1, le=20)):
    """Las últimas órdenes de una caja, de la más reciente a la más antigua."""
    return await PurchaseService.recent_by_symbol(db, symbol, limit)


@router.get("/backorders", response_model=List[Backorder])
async def backorders(db: Session):
    """Órdenes con la entrega vencida y piezas sin enviar."""
    return await PurchaseService.get_backorders(db)


@router.get("/stats/month", response_model=MonthStats)
async def month_stats(db: Session):
    """Facturación y kilos del mes en curso (hora de la planta)."""
    return await PurchaseService.month_stats(db)


@router.get("/{lot}", response_model=Purchase)
async def get_order(db: Session, lot: str = LOT):
    return await PurchaseService.get_purchase_by_arapack_lot(db, lot)


@router.get("/{lot}/runs", response_model=List[OrderRun])
async def order_runs(db: Session, lot: str = LOT):
    """En qué corridas (de cualquier semana) está la orden."""
    return await ProgramPlanningService.runs_for_order(db, lot)


# ------------------------------------------------------------------ cambios


@router.post("", response_model=Purchase, status_code=status.HTTP_201_CREATED)
async def create_order(db: Session, user: Editor, data: PurchaseCreate):
    return await PurchaseService.create_purchase(db, user, data)


@router.patch("/{lot}", response_model=Purchase)
async def update_order(db: Session, user: Editor, data: OrderUpdate, lot: str = LOT):
    """Cambia la fecha de entrega y/o la cantidad. Marca como desactualizados sus programas."""
    return await PurchaseService.update_delivery_info(
        db, user, lot, data.estimated_delivery_date, data.quantity
    )


@router.patch("/{lot}/status", response_model=Purchase)
async def change_status(db: Session, user: Editor, data: StatusChange, lot: str = LOT):
    return await PurchaseService.change_status(db, user, lot, data.status)


@router.post("/{lot}/shipments", response_model=Purchase, status_code=status.HTTP_201_CREATED)
async def create_shipment(db: Session, user: Editor, shipment: DeliveryDate, lot: str = LOT):
    return await PurchaseService.create_shipping(db, user, lot, shipment)


@router.post("/{lot}/shipments/{index}/complete", response_model=Purchase)
async def complete_shipment(
    db: Session, user: Editor, lot: str = LOT, index: int = Path(ge=0)
):
    """Marca el envío ``index`` (0 = el primero) como entregado."""
    return await PurchaseService.complete_shipping(db, user, lot, index)

