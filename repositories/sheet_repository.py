"""Consultas de láminas."""

from typing import Dict, List, Optional

from beanie import PydanticObjectId

from models.sheet import Sheet
from utils.query import ITEMS_PER_PAGE, offset_for, text_search

NUMERIC_FIELDS = ("roll_width", "ect", "p1", "p2", "p3", "grams", "speed")


def _filter(query: str, active: Optional[bool] = None) -> dict:
    query = (query or "").strip()
    filters = text_search(query, ("description", "boxes"))
    if query.isdigit():
        number = int(query)
        filters.setdefault("$or", []).extend({field: number} for field in NUMERIC_FIELDS)
    if active is not None:
        filters = {"$and": [filters, {"status": active}]} if filters else {"status": active}
    return filters


class SheetRepository:
    @staticmethod
    async def get_all(active_only: bool = False) -> List[Sheet]:
        filters = {"status": True} if active_only else {}
        return await Sheet.find(filters).sort("roll_width").to_list()

    @staticmethod
    async def get_by_id(sheet_id: PydanticObjectId) -> Optional[Sheet]:
        return await Sheet.get(sheet_id)

    @staticmethod
    async def get_by_ids(sheet_ids: List[PydanticObjectId]) -> List[Sheet]:
        if not sheet_ids:
            return []
        return await Sheet.find({"_id": {"$in": sheet_ids}}).to_list()

    @staticmethod
    async def create(sheet: Sheet) -> Sheet:
        return await sheet.insert()

    @staticmethod
    async def get_filtered(query: str, page: int, active: Optional[bool] = None) -> List[Sheet]:
        return (
            await Sheet.find(_filter(query, active))
            .sort("roll_width")
            .skip(offset_for(page))
            .limit(ITEMS_PER_PAGE)
            .to_list()
        )

    @staticmethod
    async def count(query: str, active: Optional[bool] = None) -> int:
        return await Sheet.find(_filter(query, active)).count()

    @staticmethod
    async def counts(query: str) -> Dict[str, int]:
        return {
            "todos": await SheetRepository.count(query),
            "activos": await SheetRepository.count(query, True),
            "inactivos": await SheetRepository.count(query, False),
        }
