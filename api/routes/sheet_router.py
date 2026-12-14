"""Rutas de láminas."""

import uuid
from typing import Dict, List, Optional

from fastapi import APIRouter, Query, status

from api.deps import Editor
from config.database import Session
from models.sheet import Sheet, SheetFields, SheetFit, SheetSummary, SheetUpdate
from services.sheet_service import SheetService

router = APIRouter()


@router.get("/getAll", response_model=List[Sheet])
async def get_sheets(db: Session):
    return await SheetService.get_all_sheets(db)


@router.get("/getById/{sheet_id}", response_model=Sheet)
async def get_sheet_by_id(db: Session, sheet_id: uuid.UUID):
    return await SheetService.get_sheet_by_id(db, sheet_id)


@router.post("/create", response_model=Sheet, status_code=status.HTTP_201_CREATED)
async def create_sheet(db: Session, user: Editor, sheet: SheetFields):
    return await SheetService.create_sheet(db, user, sheet)


@router.get("/getFilteredSheets", response_model=List[Sheet])
async def get_filtered_sheets(
    db: Session,
    query: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    active: Optional[bool] = None,
):
    return await SheetService.get_filtered_sheets(db, query, page, active)


@router.get("/getPages", response_model=int)
async def get_pages(
    db: Session, query: str = Query("", max_length=100), active: Optional[bool] = None
):
    return await SheetService.get_pages(db, query, active)


@router.get("/getCounts", response_model=Dict[str, int])
async def get_counts(db: Session, query: str = Query("", max_length=100)):
    """Rollos en total, activos e inactivos."""
    return await SheetService.get_counts(db, query)


@router.get("/previewFits", response_model=List[SheetFit])
async def preview_fits(
    db: Session, roll_width: float = Query(gt=0, le=400), ect: List[int] = Query(min_length=1)
):
    """Qué cajas cabrían en un rollo con ese ancho y ECT (para el formulario)."""
    return await SheetService.fits(db, roll_width, ect)


@router.get("/fitCounts", response_model=Dict[str, int])
async def get_fit_counts(db: Session):
    """Cuántas cajas caben en cada rollo (id → número de cajas)."""
    return await SheetService.fit_counts(db)


@router.get("/summary/{sheet_id}", response_model=SheetSummary)
async def get_summary(db: Session, sheet_id: uuid.UUID):
    """Cajas que caben en el rollo y su uso en la semana actual."""
    return await SheetService.summary(db, sheet_id)


@router.put("/update/{sheet_id}", response_model=Sheet)
async def update_sheet(db: Session, user: Editor, sheet_id: uuid.UUID, data: SheetUpdate):
    return await SheetService.update_sheet(db, user, sheet_id, data)


@router.patch("/changeStatus/{sheet_id}", response_model=Sheet)
async def change_status(db: Session, user: Editor, sheet_id: uuid.UUID):
    return await SheetService.change_status(db, user, sheet_id)


@router.patch("/updateAvailableMeters/{sheet_id}", response_model=Sheet)
async def update_available_meters(
    db: Session, user: Editor, sheet_id: uuid.UUID, meters: int = Query(ge=0)
):
    return await SheetService.update_available_meters(db, user, sheet_id, meters)
