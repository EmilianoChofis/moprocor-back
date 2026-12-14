"""Parámetros comunes de las listas."""

from fastapi import Query

from utils.query import ITEMS_PER_PAGE, MAX_QUERY_LENGTH

MAX_PAGE_SIZE = 1000

SEARCH = Query("", max_length=MAX_QUERY_LENGTH, description="Texto a buscar (literal)")
PAGE = Query(1, ge=1)
PAGE_SIZE = Query(ITEMS_PER_PAGE, ge=1, le=MAX_PAGE_SIZE)
