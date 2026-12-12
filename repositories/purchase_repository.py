"""Consultas de pedidos."""

from datetime import datetime
from typing import List, Optional

from models.purchase import Purchase
from utils.query import ITEMS_PER_PAGE, offset_for, text_search

SEARCH_FIELDS = ("symbol", "order_number", "client", "arapack_lot", "status")
CLOSED_STATUSES = ["COMPLETADO", "CANCELADO"]


class PurchaseRepository:
    @staticmethod
    async def get_all() -> List[Purchase]:
        return await Purchase.find_all().sort("-receipt_date").to_list()

    @staticmethod
    async def get_by_arapack_lot(arapack_lot: str) -> Optional[Purchase]:
        return await Purchase.find_one(Purchase.arapack_lot == arapack_lot)

    @staticmethod
    async def create(purchase: Purchase) -> Purchase:
        return await purchase.insert()

    @staticmethod
    async def get_filtered(query: str, page: int) -> List[Purchase]:
        return (
            await Purchase.find(text_search(query, SEARCH_FIELDS))
            .sort("-receipt_date")
            .skip(offset_for(page))
            .limit(ITEMS_PER_PAGE)
            .to_list()
        )

    @staticmethod
    async def count(query: str) -> int:
        return await Purchase.find(text_search(query, SEARCH_FIELDS)).count()

    @staticmethod
    async def get_null_delivery_dates() -> List[Purchase]:
        return await Purchase.find({"estimated_delivery_date": None}).to_list()

    @staticmethod
    async def get_pending_production() -> List[Purchase]:
        """Pedidos abiertos a los que todavía les falta producción."""
        return (
            await Purchase.find(
                {
                    "status": {"$nin": CLOSED_STATUSES},
                    "production_status": {"$in": ["PENDIENTE", "PARCIAL"]},
                }
            )
            .sort("estimated_delivery_date")
            .to_list()
        )

    @staticmethod
    async def get_backorders(now: datetime) -> List[Purchase]:
        """Pedidos con fecha de entrega vencida y piezas sin embarcar."""
        return (
            await Purchase.find(
                {
                    "status": {"$nin": CLOSED_STATUSES},
                    "estimated_delivery_date": {"$lt": now},
                    "missing_quantity": {"$gt": 0},
                }
            )
            .sort("estimated_delivery_date")
            .to_list()
        )

    @staticmethod
    async def sum_between(field: str, start: datetime, end: datetime) -> float:
        """Suma ``field`` de los pedidos recibidos en [start, end), sin cancelados."""
        pipeline = [
            {
                "$match": {
                    "receipt_date": {"$gte": start, "$lt": end},
                    "status": {"$ne": "CANCELADO"},
                }
            },
            {"$group": {"_id": None, "total": {"$sum": f"${field}"}}},
        ]
        result = await Purchase.aggregate(pipeline).to_list()
        return float(result[0]["total"]) if result else 0.0
