"""Ayudas para consultas: búsqueda segura y paginación."""

from typing import Iterable, Optional

from sqlalchemy import Select, func, or_
from sqlalchemy.sql.elements import ColumnElement

MAX_QUERY_LENGTH = 100
ITEMS_PER_PAGE = 10


def clean_query(query: Optional[str]) -> str:
    return (query or "").strip()[:MAX_QUERY_LENGTH]


def like_pattern(query: str) -> str:
    """Patrón ``%texto%`` para ILIKE con ``%``, ``_`` y ``\\`` escapados (texto literal)."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def text_search(query: str, columns: Iterable) -> Optional[ColumnElement[bool]]:
    """Condición que busca ``query`` como texto literal (sin distinguir mayúsculas)
    en cualquiera de las columnas. ``None`` si no hay texto que buscar."""
    query = clean_query(query)
    if not query:
        return None
    pattern = like_pattern(query)
    return or_(*(column.ilike(pattern, escape="\\") for column in columns))


def count_of(stmt: Select) -> Select:
    """La misma consulta, pero contando filas."""
    return stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)


def total_pages(total_items: int, per_page: int = ITEMS_PER_PAGE) -> int:
    return (total_items + per_page - 1) // per_page


def offset_for(page: int, per_page: int = ITEMS_PER_PAGE) -> int:
    return (max(page, 1) - 1) * per_page
