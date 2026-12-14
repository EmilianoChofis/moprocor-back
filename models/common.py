"""Tipos comunes de los esquemas de la API."""

import math
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Generic, List, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer

from utils.timez import to_local

# Fecha y hora en la zona horaria de la planta (ver utils/timez.py).
LocalDateTime = Annotated[datetime, AfterValidator(to_local)]

# Dinero: exacto en el servidor; en JSON se manda como número para el front.
Money = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]


class Schema(BaseModel):
    """Esquema que se puede llenar desde una fila de la base de datos."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class Identified(Schema):
    """Registro con identificador (UUID, en JSON como texto)."""

    id: uuid.UUID


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """Una página de resultados de una lista."""

    items: List[T]
    total: int = Field(description="Cuántos registros hay en total con estos filtros")
    page: int
    pages: int
    page_size: int

    @classmethod
    def of(cls, items: List[T], total: int, page: int, page_size: int) -> "Page[T]":
        return cls(items=items, total=total, page=page, page_size=page_size,
                   pages=math.ceil(total / page_size) if total else 0)
