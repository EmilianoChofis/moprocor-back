"""Ayudas para consultas: búsqueda segura y paginación."""

import re
from typing import Iterable

MAX_QUERY_LENGTH = 100
ITEMS_PER_PAGE = 15


def text_search(query: str, fields: Iterable[str]) -> dict:
    """Filtro ``$or`` que busca ``query`` como texto literal (no como regex).

    Escapar el texto evita que un usuario mande expresiones regulares costosas
    (ReDoS) o que cambie el sentido de la búsqueda.
    """
    query = (query or "").strip()[:MAX_QUERY_LENGTH]
    if not query:
        return {}
    pattern = re.escape(query)
    return {"$or": [{field: {"$regex": pattern, "$options": "i"}} for field in fields]}


def total_pages(total_items: int, per_page: int = ITEMS_PER_PAGE) -> int:
    return (total_items + per_page - 1) // per_page


def offset_for(page: int, per_page: int = ITEMS_PER_PAGE) -> int:
    return (max(page, 1) - 1) * per_page
