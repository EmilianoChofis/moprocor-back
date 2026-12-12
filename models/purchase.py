"""Modelo de orden de compra (pedido del cliente)."""

from datetime import datetime
from typing import List, Literal, Optional

import pymongo
from beanie import Document, Indexed
from pydantic import BaseModel, Field

PurchaseStatus = Literal["ABIERTO", "PARCIAL", "COMPLETADO", "CANCELADO"]
ProductionStatus = Literal["PENDIENTE", "PARCIAL", "PRODUCIDO"]

IVA = 0.16


class DeliveryDate(BaseModel):
    """Un embarque (entrega parcial o total) del pedido."""

    initial_shipping_date: datetime
    quantity: int = Field(gt=0)
    comment: str = Field(default="", max_length=500)
    finish_shipping_date: Optional[datetime] = None


class PurchaseCreate(BaseModel):
    """Datos que envía el usuario al registrar un pedido.

    Subtotal, total con IVA y kilos se calculan en el servidor.
    """

    receipt_date: datetime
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
    estimated_delivery_date: datetime
    unit_cost: float = Field(default=0.0, ge=0)
    arapack_lot: str = Field(min_length=1, max_length=40)
    weight: float = Field(default=0.0, ge=0, description="Peso por pieza en kg")
    comments: str = Field(default="", max_length=1000)


class Purchase(Document):
    """Pedido guardado en MongoDB."""

    receipt_date: datetime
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
    estimated_delivery_date: Optional[datetime] = None
    unit_cost: float = 0.0
    arapack_lot: Indexed(str, unique=True)  # type: ignore[valid-type]
    subtotal: float = 0.0
    total_invoice: float = 0.0
    weight: float = 0.0
    total_kilograms: float = 0.0
    delivery_dates: List[DeliveryDate] = Field(default_factory=list)
    missing_quantity: int = 0  # piezas por embarcar
    produced_quantity: int = 0  # piezas ya producidas en la corrugadora
    status: PurchaseStatus = "ABIERTO"
    production_status: ProductionStatus = "PENDIENTE"
    comments: str = ""
    pending_kilograms: float = 0.0
    created_at: datetime = Field(default_factory=datetime.now)
    week_of_year: Optional[int] = None

    class Settings:
        name = "purchases"
        use_state_management = True
        indexes = [
            [("status", pymongo.ASCENDING), ("production_status", pymongo.ASCENDING)],
            [("estimated_delivery_date", pymongo.ASCENDING)],
            [("receipt_date", pymongo.DESCENDING)],
            [("symbol", pymongo.ASCENDING)],
        ]

    def recalculate(self) -> None:
        """Recalcula importes, kilos y semana a partir de cantidad, costo y peso."""
        self.subtotal = round(self.unit_cost * self.quantity, 2)
        self.total_invoice = round(self.subtotal * (1 + IVA), 2)
        self.total_kilograms = round(self.weight * self.quantity, 3)
        self.pending_kilograms = round(self.weight * self.missing_quantity, 3)
        if self.estimated_delivery_date:
            self.week_of_year = self.estimated_delivery_date.isocalendar()[1]

    @property
    def pending_production(self) -> int:
        return max(0, self.quantity - self.produced_quantity)
