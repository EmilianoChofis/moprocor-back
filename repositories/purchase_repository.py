"""Consultas de pedidos."""

from datetime import datetime, timedelta
from typing import Dict, List, Literal, Optional, get_args

from models.purchase import Purchase
from utils.query import ITEMS_PER_PAGE, offset_for, text_search

SEARCH_FIELDS = ("symbol", "order_number", "client", "arapack_lot", "status")
CLOSED_STATUSES = ["COMPLETADO", "CANCELADO"]

# Vistas de la lista de órdenes (los botones de filtro de la pantalla).
PurchaseView = Literal["activas", "retrasadas", "semana", "completadas", "canceladas", "todas"]
PURCHASE_VIEWS: tuple[str, ...] = get_args(PurchaseView)
# Las vistas de órdenes vivas se ordenan por la entrega más próxima; el resto, por recepción.
_BY_DELIVERY = {"activas", "retrasadas", "semana"}


def view_filter(view: str, now: datetime) -> dict:
    """Filtro de Mongo para una vista. "Retrasadas" y "semana" se cuentan por día, no por hora."""
    today = datetime(now.year, now.month, now.day)
    active = {"status": {"$nin": CLOSED_STATUSES}}
    if view == "activas":
        return active
    if view == "retrasadas":
        return {**active, "estimated_delivery_date": {"$lt": today}}
    if view == "semana":
        return {**active, "estimated_delivery_date": {"$gte": today, "$lt": today + timedelta(days=8)}}
    if view == "completadas":
        return {"status": "COMPLETADO"}
    if view == "canceladas":
        return {"status": "CANCELADO"}
    return {}


def _list_filter(query: str, view: str, now: datetime) -> dict:
    parts = [f for f in (text_search(query, SEARCH_FIELDS), view_filter(view, now)) if f]
    return {"$and": parts} if len(parts) > 1 else (parts[0] if parts else {})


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
    async def get_filtered(
        query: str, page: int, view: str = "todas", now: Optional[datetime] = None
    ) -> List[Purchase]:
        sort = ("+estimated_delivery_date", "-receipt_date") if view in _BY_DELIVERY else ("-receipt_date",)
        return (
            await Purchase.find(_list_filter(query, view, now or datetime.now()))
            .sort(*sort)
            .skip(offset_for(page))
            .limit(ITEMS_PER_PAGE)
            .to_list()
        )

    @staticmethod
    async def count(query: str, view: str = "todas", now: Optional[datetime] = None) -> int:
        return await Purchase.find(_list_filter(query, view, now or datetime.now())).count()

    @staticmethod
    async def counts(query: str, now: Optional[datetime] = None) -> Dict[str, int]:
        """Cuántas órdenes hay en cada vista (respetando la búsqueda)."""
        now = now or datetime.now()
        return {view: await PurchaseRepository.count(query, view, now) for view in PURCHASE_VIEWS}

    @staticmethod
    async def last_by_symbol(symbol: str) -> Optional[Purchase]:
        """La orden más reciente (no cancelada) de una caja."""
        return await Purchase.find(
            {"symbol": symbol, "status": {"$ne": "CANCELADO"}}
        ).sort("-receipt_date", "-created_at").first_or_none()

    @staticmethod
    async def recent_by_symbol(symbol: str, limit: int) -> List[Purchase]:
        """Las órdenes más recientes de una caja (incluye canceladas)."""
        return await Purchase.find({"symbol": symbol}).sort(
            "-receipt_date", "-created_at"
        ).limit(limit).to_list()

    @staticmethod
    async def numeric_lots() -> List[int]:
        """Lotes que son solo dígitos (p. ej. 26014), como números."""
        docs = await Purchase.get_motor_collection().find(
            {"arapack_lot": {"$regex": r"^\d{1,12}$"}}, {"arapack_lot": 1, "_id": 0}
        ).to_list(None)
        return [int(d["arapack_lot"]) for d in docs]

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
