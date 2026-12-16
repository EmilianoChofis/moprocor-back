"""Esquemas del programa semanal de la corrugadora y sus corridas."""

import uuid
from datetime import date
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from models.common import Identified, LocalDateTime, Schema

ProgramStatus = Literal["BORRADOR", "PUBLICADO"]
RunStatus = Literal["PROGRAMADA", "PRODUCIDA"]


class SheetSnapshot(BaseModel):
    """Copia de la lámina usada, para que el programa no cambie si se edita la lámina."""

    id: str
    roll_width: float
    p1: int = 0
    p2: int = 0
    p3: int = 0
    ect: List[int] = Field(default_factory=list)


class ProcessedBox(Schema):
    """Una caja dentro de una corrida."""

    order_number: str
    arapack_lot: str
    symbol: str
    quantity: int
    output: int
    hierarchy: Literal["priority", "complement"]
    part: int
    remaining: int
    surplus: int = 0  # piezas que salen de más según el plan
    good_quantity: Optional[int] = None  # piezas buenas reales
    scrap_quantity: Optional[int] = None  # merma real


class ProducedItem(BaseModel):
    """Lo que realmente salió de un pedido en una corrida."""

    arapack_lot: str
    good_quantity: int = Field(ge=0, le=10_000_000)
    scrap_quantity: Optional[int] = Field(default=None, ge=0, le=10_000_000)


class ProductionReport(BaseModel):
    """Captura de producción real de un segmento de corrida."""

    items: List[ProducedItem] = Field(min_length=1, max_length=2)
    actual_meters: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    actual_start: Optional[LocalDateTime] = None
    actual_end: Optional[LocalDateTime] = None
    notes: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _times_in_order(self) -> "ProductionReport":
        if self.actual_start and self.actual_end and self.actual_end <= self.actual_start:
            raise ValueError("La hora de término debe ser posterior a la de inicio")
        return self


class ProductionTotals(BaseModel):
    """Plan contra realidad de las corridas producidas de la semana.

    Cada comparación usa solo las corridas donde se capturó ese dato.
    """

    planned_pieces: int = 0
    good_pieces: int = 0
    scrap_pct: Optional[float] = None  # merma / (buenas + merma)
    planned_meters: float = 0
    actual_meters: Optional[float] = None


class UnassignedOrder(BaseModel):
    """Pedido con piezas pendientes que no están en ninguna corrida."""

    arapack_lot: str
    symbol: str
    pending: int
    reason: str


class ProgramSummary(BaseModel):
    runs: int = 0
    linear_meters: float = 0
    average_refile_pct: float = 0
    roll_changes: int = 0
    authorized_refile_runs: int = 0
    late_orders: List[str] = Field(default_factory=list)


class ProductionRun(Identified):
    """Un segmento de corrida programado en la corrugadora."""

    program_id: uuid.UUID
    # Identifica la corrida lógica: si se parte en varios días, todos los
    # segmentos comparten el mismo run_key.
    run_key: str
    sequence: int
    processed_boxes: List[ProcessedBox] = Field(max_length=2)
    sheet: SheetSnapshot
    authorized_refile: bool
    refile: float
    treatment: bool
    linear_meters: float
    speed: float
    scheduled_date: date
    start_time: LocalDateTime
    end_time: LocalDateTime
    segment_index: int = 1
    segment_count: int = 1
    roll_change: bool = False
    status: RunStatus = "PROGRAMADA"
    produced_at: Optional[LocalDateTime] = None
    actual_meters: Optional[float] = None
    actual_start: Optional[LocalDateTime] = None
    actual_end: Optional[LocalDateTime] = None
    production_notes: str = ""

    @classmethod
    def from_row(cls, row) -> "ProductionRun":
        return cls(
            id=row.id, program_id=row.program_id, run_key=row.run_key, sequence=row.sequence,
            processed_boxes=[ProcessedBox.model_validate(item) for item in row.items],
            sheet=SheetSnapshot(
                id=str(row.sheet_id) if row.sheet_id else "", roll_width=row.sheet_roll_width,
                p1=row.sheet_p1, p2=row.sheet_p2, p3=row.sheet_p3, ect=list(row.sheet_ect),
            ),
            authorized_refile=row.authorized_refile, refile=row.refile,
            treatment=row.treatment, linear_meters=row.linear_meters, speed=row.speed,
            scheduled_date=row.scheduled_date, start_time=row.start_time,
            end_time=row.end_time, segment_index=row.segment_index,
            segment_count=row.segment_count, roll_change=row.roll_change, status=row.status,
            produced_at=row.produced_at, actual_meters=row.actual_meters,
            actual_start=row.actual_start, actual_end=row.actual_end,
            production_notes=row.production_notes or "",
        )


class ScheduledElsewhere(BaseModel):
    """Pedidos pendientes que no entraron porque ya están en el programa de otra semana."""

    year: int
    week: int
    status: ProgramStatus
    orders: int


class ProgramView(BaseModel):
    """Respuesta de la API: el programa con sus corridas."""

    id: Optional[str] = None
    year: int
    week: int
    status: ProgramStatus = "BORRADOR"
    generated_at: Optional[LocalDateTime] = None
    published_at: Optional[LocalDateTime] = None
    stale: bool = False
    unassigned: List[UnassignedOrder] = Field(default_factory=list)
    elsewhere: List[ScheduledElsewhere] = Field(default_factory=list)
    summary: ProgramSummary = Field(default_factory=ProgramSummary)
    production: ProductionTotals = Field(default_factory=ProductionTotals)
    production_runs: List[ProductionRun] = Field(default_factory=list)


class OrderRun(BaseModel):
    """Dónde aparece un pedido en los programas: una fila por segmento de corrida."""

    year: int
    week: int
    program_status: ProgramStatus
    run_number: int
    scheduled_date: date
    start_time: LocalDateTime
    end_time: LocalDateTime
    segment_index: int
    segment_count: int
    status: RunStatus
    quantity: int
    good_quantity: Optional[int] = None
