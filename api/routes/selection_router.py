"""Rutas de rollos seleccionados y cajas comodín."""

import uuid
from typing import List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from api.deps import Editor
from config.database import Session
from models.box import Box
from models.selection import BoxWildcardList, SheetsSelection
from models.sheet import Sheet
from services.selection_service import SelectionService

router = APIRouter()


class Compatibility(BaseModel):
    valid_box_wildcards: List[Box]
    valid_sheets: List[Sheet]


@router.get("/sheets/current", response_model=List[Sheet])
async def get_current_sheet_selection(db: Session):
    return await SelectionService.get_current_sheet_selection(db)


@router.post("/sheets", response_model=SheetsSelection)
async def update_sheet_selection(db: Session, user: Editor, sheet_ids: List[uuid.UUID]):
    return await SelectionService.update_sheet_selection(db, user, sheet_ids)


@router.get("/boxes/wildcards/current", response_model=Optional[BoxWildcardList])
async def get_current_box_wildcards(db: Session):
    return await SelectionService.get_current_box_wildcards(db)


@router.post("/boxes/wildcards", response_model=BoxWildcardList)
async def update_box_wildcards(db: Session, user: Editor, box_symbols: List[str]):
    return await SelectionService.update_box_wildcards(db, user, box_symbols)


@router.get("/filter/{symbol:path}", response_model=Compatibility)
async def filter_by_box_compatibility(db: Session, symbol: str):
    return await SelectionService.filter_by_box_compatibility(db, symbol)
