"""Rutas de rollos seleccionados y cajas comodín: /v1/selections."""

import uuid
from typing import List, Optional

from fastapi import APIRouter

from api.deps import Editor
from config.database import Session
from models.selection import BoxWildcardList, SheetsSelection
from models.sheet import Sheet
from services.selection_service import SelectionService

router = APIRouter()


@router.get("/sheets", response_model=List[Sheet])
async def get_sheet_selection(db: Session):
    return await SelectionService.get_current_sheet_selection(db)


@router.put("/sheets", response_model=SheetsSelection)
async def set_sheet_selection(db: Session, user: Editor, sheet_ids: List[uuid.UUID]):
    return await SelectionService.update_sheet_selection(db, user, sheet_ids)


@router.get("/wildcards", response_model=Optional[BoxWildcardList])
async def get_box_wildcards(db: Session):
    return await SelectionService.get_current_box_wildcards(db)


@router.put("/wildcards", response_model=BoxWildcardList)
async def set_box_wildcards(db: Session, user: Editor, box_symbols: List[str]):
    return await SelectionService.update_box_wildcards(db, user, box_symbols)
