"""Rutas del programa semanal de la corrugadora."""

from typing import List

from beanie import PydanticObjectId
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from api.deps import CanEdit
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
async def get_week(year: int = YEAR, week: int = WEEK):
    return await ProgramPlanningService.get_program(year, week)


@router.get("/order-runs", response_model=List[OrderRun])
async def order_runs(arapack_lot: str = Query(min_length=1, max_length=40)):
    """En qué corridas (de cualquier semana) está un pedido."""
    return await ProgramPlanningService.runs_for_order(arapack_lot)


@router.post("/generate", response_model=ProgramView, dependencies=[CanEdit])
async def generate(year: int = YEAR, week: int = WEEK, force: bool = False):
    """Genera (o regenera) automáticamente el programa de la semana."""
    return await ProgramPlanningService.generate(year, week, force=force)


@router.post("/{program_id}/publish", response_model=ProgramView, dependencies=[CanEdit])
async def publish(program_id: PydanticObjectId):
    return await ProgramPlanningService.publish(program_id)


@router.put("/{program_id}/order", response_model=ProgramView, dependencies=[CanEdit])
async def reorder(program_id: PydanticObjectId, data: ReorderRequest):
    return await ProgramPlanningService.reorder(program_id, data.run_keys)


@router.delete("/{program_id}/runs/{run_key}", response_model=ProgramView, dependencies=[CanEdit])
async def delete_run(program_id: PydanticObjectId, run_key: str):
    return await ProgramPlanningService.delete_run(program_id, run_key)


@router.patch("/runs/{run_id}/status", response_model=ProductionRun, dependencies=[CanEdit])
async def set_run_status(run_id: PydanticObjectId, data: RunStatusRequest):
    return await ProgramPlanningService.set_run_status(run_id, data.status)
