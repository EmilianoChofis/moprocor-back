"""Tipos comunes de los esquemas de la API."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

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
    """El front identifica cada registro por ``_id`` (texto)."""

    id: uuid.UUID = Field(alias="_id")
