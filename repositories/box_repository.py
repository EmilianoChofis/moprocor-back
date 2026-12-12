"""Consultas de cajas."""

from typing import Dict, List, Optional

from beanie import PydanticObjectId

from models.box import Box, BoxStatus
from utils.query import ITEMS_PER_PAGE, offset_for, text_search

SEARCH_FIELDS = ("symbol", "liner", "flute", "client", "status", "type")


BOX_STATUSES: tuple = ("APPROVED", "PENDING", "OBSOLETE")


def _filter(query: str, status: Optional[BoxStatus] = None) -> dict:
    filters = text_search(query, SEARCH_FIELDS)
    if query.strip().isdigit():
        # El ECT es numérico: se busca por igualdad en lugar de regex.
        filters.setdefault("$or", []).append({"ect": int(query.strip())})
    if status:
        filters = {"$and": [filters, {"status": status}]} if filters else {"status": status}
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
    async def get_filtered(query: str, page: int, status: Optional[BoxStatus] = None) -> List[Box]:
        return (
            await Box.find(_filter(query, status))
            .sort("symbol")
            .skip(offset_for(page))
            .limit(ITEMS_PER_PAGE)
            .to_list()
        )

    @staticmethod
    async def count(query: str, status: Optional[BoxStatus] = None) -> int:
        return await Box.find(_filter(query, status)).count()

    @staticmethod
    async def counts(query: str) -> Dict[str, int]:
        """Cuántas cajas hay por estado (y en total) para la búsqueda."""
        result = {"todas": await BoxRepository.count(query)}
        for status in BOX_STATUSES:
            result[status] = await BoxRepository.count(query, status)
        return result

    @staticmethod
    async def get_all_symbols() -> List[str]:
        return sorted(await Box.distinct("symbol"))
