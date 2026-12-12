"""Lógica de negocio de láminas."""

from typing import List

from beanie import PydanticObjectId
from fastapi import HTTPException

from models.sheet import Sheet, SheetFields, SheetUpdate
from repositories.box_repository import BoxRepository
from repositories.sheet_repository import SheetRepository
from utils.query import total_pages


class SheetService:
    @staticmethod
    async def get_all_sheets() -> List[Sheet]:
        return await SheetRepository.get_all()

    @staticmethod
    async def get_sheet_by_id(sheet_id: PydanticObjectId) -> Sheet:
        sheet = await SheetRepository.get_by_id(sheet_id)
        if not sheet:
            raise HTTPException(status_code=404, detail="Lámina no encontrada")
        return sheet

    @staticmethod
    async def _check_boxes(symbols: List[str]) -> List[str]:
        unique = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
        found = {b.symbol for b in await BoxRepository.get_by_symbols(unique)}
        missing = [s for s in unique if s not in found]
        if missing:
            raise HTTPException(
                status_code=422, detail=f"No existen las cajas: {', '.join(missing)}"
            )
        return unique

    @staticmethod
    async def create_sheet(data: SheetFields) -> Sheet:
        data.boxes = await SheetService._check_boxes(data.boxes)
        data.ect = sorted(set(data.ect))
        return await SheetRepository.create(Sheet(**data.model_dump()))

    @staticmethod
    async def get_filtered_sheets(query: str, page: int) -> List[Sheet]:
        return await SheetRepository.get_filtered(query, page)

    @staticmethod
    async def get_pages(query: str) -> int:
        return total_pages(await SheetRepository.count(query))

    @staticmethod
    async def update_sheet(sheet_id: PydanticObjectId, data: SheetUpdate) -> Sheet:
        sheet = await SheetService.get_sheet_by_id(sheet_id)
        changes = data.model_dump(exclude_unset=True, exclude_none=True)
        if "boxes" in changes:
            changes["boxes"] = await SheetService._check_boxes(changes["boxes"])
        if "ect" in changes:
            changes["ect"] = sorted(set(changes["ect"]))
        for key, value in changes.items():
            setattr(sheet, key, value)
        await sheet.save()
        return sheet

    @staticmethod
    async def change_status(sheet_id: PydanticObjectId) -> Sheet:
        sheet = await SheetService.get_sheet_by_id(sheet_id)
        sheet.status = not sheet.status
        await sheet.save()
        return sheet

    @staticmethod
    async def update_available_meters(sheet_id: PydanticObjectId, meters: int) -> Sheet:
        sheet = await SheetService.get_sheet_by_id(sheet_id)
        sheet.available_meters = meters
        await sheet.save()
        return sheet
