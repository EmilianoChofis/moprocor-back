"""Rutas de láminas (rollos): /v1/sheets."""

import uuid
from typing import Dict, List, Optional

from fastapi import APIRouter, Query, status

from api.deps import Editor
from api.routes.params import PAGE, PAGE_SIZE, SEARCH
from config.database import Session
from models.common import Page
from models.sheet import Sheet, SheetFields, SheetFit, SheetSummary, SheetUpdate
from services.sheet_service import SheetService

router = APIRouter()


@router.get("", response_model=Page[Sheet])
async def list_sheets(
    db: Session,
    q: str = SEARCH,
    page: int = PAGE,
    page_size: int = PAGE_SIZE,
    active: Optional[bool] = None,
):
    """Rollos por ancho, con búsqueda (descripción, cajas, números) y filtro de activos."""
    return await SheetService.list_sheets(db, q, page, page_size, active)


@router.get("/counts", response_model=Dict[str, int])
async def counts(db: Session, q: str = SEARCH):
    """Rollos en total, activos e inactivos."""
    return await SheetService.get_counts(db, q)


@router.get("/fit-counts", response_model=Dict[str, int])
async def fit_counts(db: Session):
    """Cuántas cajas caben en cada rollo (id → número de cajas)."""
    return await SheetService.fit_counts(db)


@router.get("/preview-fits", response_model=List[SheetFit])
async def preview_fits(
    db: Session, roll_width: float = Query(gt=0, le=400), ect: List[int] = Query(min_length=1)
):
    """Qué cajas cabrían en un rollo con ese ancho y ECT (para el formulario)."""
    return await SheetService.fits(db, roll_width, ect)


@router.get("/{sheet_id}", response_model=Sheet)
async def get_sheet(db: Session, sheet_id: uuid.UUID):
    return await SheetService.get_sheet_by_id(db, sheet_id)


@router.get("/{sheet_id}/summary", response_model=SheetSummary)
async def summary(db: Session, sheet_id: uuid.UUID):
    """Cajas que caben en el rollo y su uso en la semana actual."""
    return await SheetService.summary(db, sheet_id)


@router.post("", response_model=Sheet, status_code=status.HTTP_201_CREATED)
async def create_sheet(db: Session, user: Editor, sheet: SheetFields):
    return await SheetService.create_sheet(db, user, sheet)


@router.patch("/{sheet_id}", response_model=Sheet)
async def update_sheet(db: Session, user: Editor, sheet_id: uuid.UUID, data: SheetUpdate):
    """Cambio parcial: solo los campos enviados (p. ej. ``{"status": false}`` lo desactiva)."""
    return await SheetService.update_sheet(db, user, sheet_id, data)
