"""Rutas de láminas."""

from typing import List

from beanie import PydanticObjectId
from fastapi import APIRouter, Query, status

from api.deps import CanEdit
from models.sheet import Sheet, SheetFields, SheetUpdate
from services.sheet_service import SheetService

router = APIRouter()


@router.get("/getAll", response_model=List[Sheet])
async def get_sheets():
    return await SheetService.get_all_sheets()


@router.get("/getById/{sheet_id}", response_model=Sheet)
async def get_sheet_by_id(sheet_id: PydanticObjectId):
    return await SheetService.get_sheet_by_id(sheet_id)


@router.post(
    "/create", response_model=Sheet, status_code=status.HTTP_201_CREATED, dependencies=[CanEdit]
)
async def create_sheet(sheet: SheetFields):
    return await SheetService.create_sheet(sheet)


@router.get("/getFilteredSheets", response_model=List[Sheet])
async def get_filtered_sheets(query: str = Query("", max_length=100), page: int = Query(1, ge=1)):
    return await SheetService.get_filtered_sheets(query, page)


@router.get("/getPages", response_model=int)
async def get_pages(query: str = Query("", max_length=100)):
    return await SheetService.get_pages(query)


@router.put("/update/{sheet_id}", response_model=Sheet, dependencies=[CanEdit])
async def update_sheet(sheet_id: PydanticObjectId, data: SheetUpdate):
    return await SheetService.update_sheet(sheet_id, data)


@router.patch("/changeStatus/{sheet_id}", response_model=Sheet, dependencies=[CanEdit])
async def change_status(sheet_id: PydanticObjectId):
    return await SheetService.change_status(sheet_id)


@router.patch("/updateAvailableMeters/{sheet_id}", response_model=Sheet, dependencies=[CanEdit])
async def update_available_meters(sheet_id: PydanticObjectId, meters: int = Query(ge=0)):
    return await SheetService.update_available_meters(sheet_id, meters)
