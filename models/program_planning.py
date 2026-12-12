"""Modelos del programa semanal de la corrugadora y sus corridas."""

from datetime import date, datetime
from typing import List, Literal, Optional

import pymongo
from beanie import Document, PydanticObjectId
from pydantic import BaseModel, Field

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


class ProcessedBox(BaseModel):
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


class ProductionRun(Document):
    """Una corrida programada en la corrugadora."""

    program_id: PydanticObjectId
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
    start_time: datetime
    end_time: datetime
    segment_index: int = 1
    segment_count: int = 1
    roll_change: bool = False
    status: RunStatus = "PROGRAMADA"
    produced_at: Optional[datetime] = None

    class Settings:
        name = "production_runs"
        indexes = [
            [("program_id", pymongo.ASCENDING), ("sequence", pymongo.ASCENDING)],
            [("processed_boxes.arapack_lot", pymongo.ASCENDING), ("status", pymongo.ASCENDING)],
        ]


class ScheduledElsewhere(BaseModel):
    """Pedidos pendientes que no entraron porque ya están en el programa de otra semana."""

    year: int
    week: int
    status: ProgramStatus
    orders: int


class ProgramPlanning(Document):
    """Programa de una semana (año ISO + número de semana ISO)."""

    year: int
    week: int
    status: ProgramStatus = "BORRADOR"
    generated_at: Optional[datetime] = None
    published_at: Optional[datetime] = None
    # Se marca cuando cambia un pedido incluido y conviene regenerar el programa.
    stale: bool = False
    unassigned: List[UnassignedOrder] = Field(default_factory=list)
    elsewhere: List[ScheduledElsewhere] = Field(default_factory=list)
    summary: ProgramSummary = Field(default_factory=ProgramSummary)

    class Settings:
        name = "program_planning"
        indexes = [
            pymongo.IndexModel(
                [("year", pymongo.ASCENDING), ("week", pymongo.ASCENDING)], unique=True
            )
        ]


class ProgramView(BaseModel):
    """Respuesta de la API: el programa con sus corridas."""

    id: Optional[str] = None
    year: int
    week: int
    status: ProgramStatus = "BORRADOR"
    generated_at: Optional[datetime] = None
    published_at: Optional[datetime] = None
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
    start_time: datetime
    end_time: datetime
    segment_index: int
    segment_count: int
    status: RunStatus
    quantity: int
