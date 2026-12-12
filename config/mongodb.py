"""Conexión a MongoDB e inicialización de Beanie (crea los índices declarados)."""

from beanie import init_beanie
from motor.motor_asyncio import AsyncIOMotorClient

from config.logging import logger
from config.settings import settings
from models.box import Box
from models.program_planning import ProductionRun, ProgramPlanning
from models.purchase import Purchase
from models.selection import BoxWildcardList, SheetsSelection
from models.sheet import Sheet
from models.user import User

DOCUMENT_MODELS = [
    Box,
    Sheet,
    Purchase,
    ProgramPlanning,
    ProductionRun,
    BoxWildcardList,
    SheetsSelection,
    User,
]

_client: AsyncIOMotorClient | None = None


async def init_db(url: str | None = None, db_name: str | None = None) -> AsyncIOMotorClient:
    """Conecta a MongoDB y registra los modelos. Lanza excepción si no hay conexión."""
    global _client
    logger.info("Conectando a MongoDB...")
    client = AsyncIOMotorClient(
        url or settings.mongodb_url, serverSelectionTimeoutMS=10000, tz_aware=False
    )
    await client.admin.command("ping")
    await init_beanie(
        database=client[db_name or settings.mongodb_db_name],
        document_models=DOCUMENT_MODELS,
    )
    _client = client
    logger.info("MongoDB listo")
    return client


def close_db() -> None:
    if _client is not None:
        _client.close()
