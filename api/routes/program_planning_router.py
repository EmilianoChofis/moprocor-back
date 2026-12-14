"""Rutas del programa semanal de la corrugadora."""

import uuid
from typing import List

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from api.deps import Editor
from config.database import Session
from models.program_planning import OrderRun, ProductionRun, ProgramView, RunStatus
from services.program_planning_service import ProgramPlanningService

router = APIRouter()

YEAR = Query(ge=2000, le=2100)
WEEK = Query(ge=1, le=53)


class ReorderRequest(BaseModel):
    run_keys: List[str] = Field(min_length=1)


class RunStatusRequest(BaseModel):
    status: RunStatus


@router.get("/week", response_model=ProgramView)
async def get_week(db: Session, year: int = YEAR, week: int = WEEK):
    return await ProgramPlanningService.get_program(db, year, week)


@router.get("/order-runs", response_model=List[OrderRun])
async def order_runs(db: Session, arapack_lot: str = Query(min_length=1, max_length=40)):
    """En qué corridas (de cualquier semana) está un pedido."""
    return await ProgramPlanningService.runs_for_order(db, arapack_lot)


@router.post("/generate", response_model=ProgramView)
async def generate(db: Session, user: Editor, year: int = YEAR, week: int = WEEK,
                   force: bool = False):
    """Genera (o regenera) automáticamente el programa de la semana."""
    return await ProgramPlanningService.generate(db, user, year, week, force=force)


@router.post("/{program_id}/publish", response_model=ProgramView)
async def publish(db: Session, user: Editor, program_id: uuid.UUID):
    return await ProgramPlanningService.publish(db, user, program_id)


@router.put("/{program_id}/order", response_model=ProgramView)
async def reorder(db: Session, user: Editor, program_id: uuid.UUID, data: ReorderRequest):
    return await ProgramPlanningService.reorder(db, user, program_id, data.run_keys)


@router.delete("/{program_id}/runs/{run_key}", response_model=ProgramView)
async def delete_run(db: Session, user: Editor, program_id: uuid.UUID, run_key: str):
    return await ProgramPlanningService.delete_run(db, user, program_id, run_key)


@router.patch("/runs/{run_id}/status", response_model=ProductionRun)
async def set_run_status(db: Session, user: Editor, run_id: uuid.UUID, data: RunStatusRequest):
    return await ProgramPlanningService.set_run_status(db, user, run_id, data.status)
