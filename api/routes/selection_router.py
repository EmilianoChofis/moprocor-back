"""Rutas de rollos seleccionados y cajas comodín."""

from typing import Dict, List, Optional

from beanie import PydanticObjectId
from fastapi import APIRouter

from api.deps import CanEdit
from models.selection import BoxWildcardList, SheetsSelection
from models.sheet import Sheet
from services.selection_service import SelectionService

router = APIRouter()


@router.get("/sheets/current", response_model=List[Sheet])
async def get_current_sheet_selection():
    return await SelectionService.get_current_sheet_selection()


@router.post("/sheets", response_model=SheetsSelection, dependencies=[CanEdit])
async def update_sheet_selection(sheet_ids: List[PydanticObjectId]):
    return await SelectionService.update_sheet_selection(sheet_ids)


@router.get("/boxes/wildcards/current", response_model=Optional[BoxWildcardList])
async def get_current_box_wildcards():
    return await SelectionService.get_current_box_wildcards()


@router.post("/boxes/wildcards", response_model=BoxWildcardList, dependencies=[CanEdit])
async def update_box_wildcards(box_symbols: List[str]):
    return await SelectionService.update_box_wildcards(box_symbols)


@router.get("/filter/{symbol:path}", response_model=Dict[str, list])
async def filter_by_box_compatibility(symbol: str):
    return await SelectionService.filter_by_box_compatibility(symbol)
