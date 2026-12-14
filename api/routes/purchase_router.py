"""Rutas de pedidos."""

from typing import Dict, List, Optional

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from api.deps import Editor
from config.database import Session
from models.common import LocalDateTime
from models.purchase import DeliveryDate, Purchase, PurchaseCreate, PurchaseStatus
from repositories.purchase_repository import PurchaseView
from services.purchase_service import PurchaseService

router = APIRouter()


class UpdateDeliveryInfo(BaseModel):
    new_delivery_date: Optional[LocalDateTime] = None
    new_quantity: Optional[int] = Field(default=None, gt=0)


class LastOrder(BaseModel):
    order_number: str
    arapack_lot: str
    receipt_date: Optional[LocalDateTime] = None
    quantity: int
    unit_cost: float


class OrderDefaults(BaseModel):
    next_lot: Optional[str] = None
    last_order: Optional[LastOrder] = None


class Backorder(BaseModel):
    arapack_lot: str
    estimated_delivery_date: Optional[LocalDateTime] = None
    quantity: int = 0
    missing_quantity: int = 0
    delivery_delay_days: int = 0


@router.get("/getAll", response_model=List[Purchase])
async def get_purchases(db: Session):
    return await PurchaseService.get_all_purchases(db)


@router.get("/getByArapackLot", response_model=Purchase)
async def get_purchase_by_lot(db: Session, arapack_lot: str = Query(min_length=1, max_length=40)):
    return await PurchaseService.get_purchase_by_arapack_lot(db, arapack_lot)


@router.get("/getFilteredPurchases", response_model=List[Purchase])
async def get_filtered_purchases(
    db: Session,
    query: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    view: PurchaseView = "todas",
):
    return await PurchaseService.get_filtered_purchases(db, query, page, view)


class RecentOrder(BaseModel):
    order_number: str
    arapack_lot: str
    receipt_date: Optional[LocalDateTime] = None
    quantity: int
    status: PurchaseStatus


@router.get("/recentBySymbol", response_model=List[RecentOrder])
async def recent_by_symbol(
    db: Session,
    symbol: str = Query(..., min_length=1, max_length=120), limit: int = Query(3, ge=1, le=20)
):
    """Las últimas órdenes de una caja, de la más reciente a la más antigua."""
    return await PurchaseService.recent_by_symbol(db, symbol, limit)


@router.get("/orderDefaults", response_model=OrderDefaults)
async def order_defaults(db: Session, symbol: str = Query("", max_length=120)):
    """Sugerencias para capturar una orden: siguiente lote y la última orden de la caja."""
    return await PurchaseService.order_defaults(db, symbol)


@router.get("/getFilterPurchasesByStatus", response_model=List[Purchase])
async def get_pending_production(db: Session):
    """Pedidos abiertos con producción pendiente, ordenados por fecha de entrega."""
    return await PurchaseService.get_pending_production(db)


@router.get("/getPages", response_model=int)
async def get_pages(
    db: Session, query: str = Query("", max_length=100), view: PurchaseView = "todas"
):
    return await PurchaseService.get_pages(db, query, view)


@router.get("/getCounts", response_model=Dict[str, int])
async def get_counts(db: Session, query: str = Query("", max_length=100)):
    """Cuántas órdenes hay en cada vista de la lista (activas, retrasadas, …)."""
    return await PurchaseService.get_counts(db, query)


@router.post("/create", response_model=Purchase, status_code=status.HTTP_201_CREATED)
async def create_purchase(db: Session, user: Editor, purchase: PurchaseCreate):
    return await PurchaseService.create_purchase(db, user, purchase)


@router.patch("/update_delivery_date/{arapack_lot}", response_model=Purchase)
async def update_delivery_date(
    db: Session, user: Editor, arapack_lot: str, update_data: UpdateDeliveryInfo
):
    return await PurchaseService.update_delivery_info(
        db, user, arapack_lot, update_data.new_delivery_date, update_data.new_quantity
    )


@router.get("/getNullDeliveryDates", response_model=List[Purchase])
async def get_null_delivery_dates(db: Session):
    return await PurchaseService.get_null_delivery_dates(db)


@router.patch("/createShipping/{arapack_lot}", response_model=Purchase)
async def create_shipping(db: Session, user: Editor, arapack_lot: str, shipping: DeliveryDate):
    return await PurchaseService.create_shipping(db, user, arapack_lot, shipping)


@router.patch("/completeShipping/{arapack_lot}", response_model=Purchase)
async def complete_shipping(
    db: Session, user: Editor, arapack_lot: str, index: int = Query(ge=0)
):
    return await PurchaseService.complete_shipping(db, user, arapack_lot, index)


@router.get("/getMonthlyInvoice", response_model=float)
async def get_monthly_invoice(db: Session):
    return await PurchaseService.get_monthly_invoice(db)


@router.get("/getBackorders", response_model=List[Backorder])
async def get_backorders(db: Session):
    return await PurchaseService.get_backorders(db)


@router.get("/getMonthlyKilograms", response_model=float)
async def get_monthly_kilograms(db: Session):
    return await PurchaseService.get_monthly_kilograms(db)


@router.patch("/changeStatus/{arapack_lot}", response_model=Purchase)
async def change_status(db: Session, user: Editor, arapack_lot: str, new_status: PurchaseStatus):
    return await PurchaseService.change_status(db, user, arapack_lot, new_status)
