"""Consultas de cajas."""

from typing import List, Optional

from beanie import PydanticObjectId

from models.box import Box
from utils.query import ITEMS_PER_PAGE, offset_for, text_search

SEARCH_FIELDS = ("symbol", "liner", "flute", "client", "status", "type")


def _filter(query: str) -> dict:
    filters = text_search(query, SEARCH_FIELDS)
    if query.strip().isdigit():
        # El ECT es numérico: se busca por igualdad en lugar de regex.
        filters.setdefault("$or", []).append({"ect": int(query.strip())})
    return filters


class BoxRepository:
    @staticmethod
    async def get_all() -> List[Box]:
        return await Box.find_all().sort("symbol").to_list()

    @staticmethod
    async def get_by_symbol(symbol: str) -> Optional[Box]:
        return await Box.find_one(Box.symbol == symbol)

    @staticmethod
    async def get_by_symbols(symbols: List[str]) -> List[Box]:
        if not symbols:
            return []
        return await Box.find({"symbol": {"$in": symbols}}).to_list()

    @staticmethod
    async def get_by_id(box_id: PydanticObjectId) -> Optional[Box]:
        return await Box.get(box_id)

    @staticmethod
    async def create(box: Box) -> Box:
        return await box.insert()

    @staticmethod
    async def get_filtered(query: str, page: int) -> List[Box]:
        return (
            await Box.find(_filter(query))
            .sort("symbol")
            .skip(offset_for(page))
            .limit(ITEMS_PER_PAGE)
            .to_list()
        )

    @staticmethod
    async def count(query: str) -> int:
        return await Box.find(_filter(query)).count()

    @staticmethod
    async def get_all_symbols() -> List[str]:
        return sorted(await Box.distinct("symbol"))
