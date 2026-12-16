"""Rutas del programa semanal de la corrugadora: /v1/programs y /v1/runs."""

import uuid
from typing import List, Optional

from fastapi import APIRouter, Path
from pydantic import BaseModel, Field, model_validator

from api.deps import Editor
from config.database import Session
from models.program_planning import ProductionReport, ProductionRun, ProgramView, RunStatus
from services.program_planning_service import ProgramPlanningService

programs = APIRouter()
runs = APIRouter()

YEAR = Path(ge=2000, le=2100, description="Año ISO")
WEEK = Path(ge=1, le=53, description="Semana ISO")


class ReorderRequest(BaseModel):
    run_keys: List[str] = Field(min_length=1)


class RunUpdate(BaseModel):
    status: RunStatus
    # Sin ``production``, se toma que salieron exactamente las piezas del plan.
    production: Optional[ProductionReport] = None

    @model_validator(mode="after")
    def _only_when_produced(self) -> "RunUpdate":
        if self.production and self.status != "PRODUCIDA":
            raise ValueError("La producción real solo se captura en corridas producidas")
        return self


@programs.get("/{year}/{week}", response_model=ProgramView)
async def get_week(db: Session, year: int = YEAR, week: int = WEEK):
    """El programa de la semana (vacío, sin ``id``, si todavía no se genera)."""
    return await ProgramPlanningService.get_program(db, year, week)


@programs.post("/{year}/{week}/generate", response_model=ProgramView)
async def generate(db: Session, user: Editor, year: int = YEAR, week: int = WEEK,
                   force: bool = False):
    """Genera (o regenera) el programa. Si ya está publicado, hay que mandar ``force=true``."""
    return await ProgramPlanningService.generate(db, user, year, week, force=force)


@programs.post("/{program_id}/publish", response_model=ProgramView)
async def publish(db: Session, user: Editor, program_id: uuid.UUID):
    return await ProgramPlanningService.publish(db, user, program_id)


@programs.put("/{program_id}/order", response_model=ProgramView)
async def reorder(db: Session, user: Editor, program_id: uuid.UUID, data: ReorderRequest):
    """Nuevo orden de las corridas pendientes (todas, por ``run_key``); recalcula horarios."""
    return await ProgramPlanningService.reorder(db, user, program_id, data.run_keys)


@programs.delete("/{program_id}/runs/{run_key}", response_model=ProgramView)
async def delete_run(db: Session, user: Editor, program_id: uuid.UUID, run_key: str):
    return await ProgramPlanningService.delete_run(db, user, program_id, run_key)


@runs.patch("/{run_id}", response_model=ProductionRun)
async def update_run(db: Session, user: Editor, run_id: uuid.UUID, data: RunUpdate):
    """Marca un segmento como producido (o lo revierte) y suma las piezas buenas a las órdenes.

    Volver a mandar ``production`` en una corrida ya producida corrige la captura.
    """
    return await ProgramPlanningService.set_run_status(
        db, user, run_id, data.status, data.production
    )
