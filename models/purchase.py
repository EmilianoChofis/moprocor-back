"""Esquemas de orden de compra (pedido del cliente)."""

from decimal import ROUND_HALF_UP, Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from models.common import Identified, LocalDateTime, Money, Schema
from utils.timez import to_local

PurchaseStatus = Literal["ABIERTO", "PARCIAL", "COMPLETADO", "CANCELADO"]
ProductionStatus = Literal["PENDIENTE", "PARCIAL", "PRODUCIDO"]

IVA = Decimal("0.16")
CENTS = Decimal("0.01")


class DeliveryDate(Schema):
    """Un embarque (entrega parcial o total) del pedido."""

    initial_shipping_date: LocalDateTime
    quantity: int = Field(gt=0)
    comment: str = Field(default="", max_length=500)
    finish_shipping_date: Optional[LocalDateTime] = None


class PurchaseCreate(BaseModel):
    """Datos que envía el usuario al registrar un pedido.

    Subtotal, total con IVA y kilos se calculan en el servidor.
    """

    receipt_date: LocalDateTime
    order_number: str = Field(min_length=1, max_length=60)
    client: str = Field(min_length=1, max_length=120)
    symbol: str = Field(min_length=1, max_length=120)
    repetition_new: str = Field(default="REPETICION", max_length=30)
    type: str = Field(default="", max_length=40)
    flute: str = Field(default="", max_length=10)
    liner: str = Field(default="", max_length=40)
    ect: int = Field(gt=0, le=200)
    number_of_inks: int = Field(default=0, ge=0, le=8)
    quantity: int = Field(gt=0)
    estimated_delivery_date: LocalDateTime
    unit_cost: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=4)
    arapack_lot: str = Field(min_length=1, max_length=40)
    weight: float = Field(default=0.0, ge=0, description="Peso por pieza en kg")
    comments: str = Field(default="", max_length=1000)


class Purchase(Identified):
    """Pedido tal como lo devuelve la API."""

    receipt_date: LocalDateTime
    order_number: str
    client: str
    symbol: str
    repetition_new: str = "REPETICION"
    type: str = ""
    flute: str = ""
    liner: str = ""
    ect: int
    number_of_inks: int = 0
    quantity: int
    estimated_delivery_date: Optional[LocalDateTime] = None
    unit_cost: Money = Decimal(0)
    arapack_lot: str
    subtotal: Money = Decimal(0)
    total_invoice: Money = Decimal(0)
    weight: float = 0.0
    total_kilograms: float = 0.0
    delivery_dates: List[DeliveryDate] = Field(default_factory=list)
    missing_quantity: int = 0  # piezas por embarcar
    produced_quantity: int = 0  # piezas ya producidas en la corrugadora
    status: PurchaseStatus = "ABIERTO"
    production_status: ProductionStatus = "PENDIENTE"
    comments: str = ""
    pending_kilograms: float = 0.0
    created_at: LocalDateTime
    week_of_year: Optional[int] = None

    @classmethod
    def from_row(cls, row) -> "Purchase":
        data = {c: getattr(row, c) for c in cls.model_fields if c not in ("delivery_dates",)}
        data["delivery_dates"] = [DeliveryDate.model_validate(s) for s in row.shipments]
        return cls(**data)


def recalculate(row) -> None:
    """Recalcula importes, kilos y semana de una fila de pedido."""
    unit_cost = Decimal(str(row.unit_cost or 0))
    row.subtotal = (unit_cost * row.quantity).quantize(CENTS, ROUND_HALF_UP)
    row.total_invoice = (row.subtotal * (1 + IVA)).quantize(CENTS, ROUND_HALF_UP)
    row.total_kilograms = round((row.weight or 0) * row.quantity, 3)
    row.pending_kilograms = round((row.weight or 0) * row.missing_quantity, 3)
    if row.estimated_delivery_date:
        row.week_of_year = to_local(row.estimated_delivery_date).isocalendar()[1]


def production_status_for(produced: int, quantity: int) -> str:
    if produced >= quantity:
        return "PRODUCIDO"
    if produced > 0:
        return "PARCIAL"
    return "PENDIENTE"
