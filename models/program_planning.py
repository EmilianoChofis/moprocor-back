"""Esquemas del programa semanal de la corrugadora y sus corridas."""

import uuid
from datetime import date
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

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


class UnassignedOrder(BaseModel):
    """Pedido que el optimizador no pudo programar."""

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
            produced_at=row.produced_at,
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
