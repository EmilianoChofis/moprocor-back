"""Conexión a PostgreSQL y sesión por petición.

Cada petición HTTP usa una sola transacción: si el endpoint termina bien se
confirma (commit) antes de enviar la respuesta; si lanza cualquier error se
deshace (rollback) completa. Así una operación de varios pasos (p. ej. regenerar
el programa) nunca queda a medias.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config.logging import logger
from config.settings import settings

engine = create_async_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    pool_pre_ping=True,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def check_db() -> None:
    """Verifica la conexión al arrancar. Lanza excepción si no hay base de datos."""
    logger.info("Conectando a PostgreSQL...")
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    logger.info("PostgreSQL listo")


async def close_db() -> None:
    await engine.dispose()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        async with session.begin():
            yield session


Session = Annotated[AsyncSession, Depends(get_session)]
