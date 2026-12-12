"""Modelo de caja (diseño/ficha técnica)."""

from typing import Literal, Optional

import pymongo
from beanie import Document, Indexed
from pydantic import ConfigDict, BaseModel, Field

BoxStatus = Literal["APPROVED", "OBSOLETE", "PENDING"]


class Crease(BaseModel):
    """Medidas de los suajes/marcas de la caja (cm)."""

    r1: Optional[float] = Field(default=None, ge=0)
    r2: Optional[float] = Field(default=None, ge=0)
    r3: Optional[float] = Field(default=None, ge=0)


class Ink(BaseModel):
    """Tintas GCMI usadas en la caja."""

    gcmi_1: Optional[str] = Field(default=None, max_length=50)
    gcmi_2: Optional[str] = Field(default=None, max_length=50)
    gcmi_3: Optional[str] = Field(default=None, max_length=50)
    gcmi_4: Optional[str] = Field(default=None, max_length=50)


class BoxFields(BaseModel):
    """Campos editables de una caja (se usan para crear y actualizar)."""

    symbol: str = Field(min_length=1, max_length=120)
    ect: int = Field(gt=0, le=200)
    liner: str = Field(min_length=1, max_length=40)
    width: float = Field(gt=0, le=1000, description="Ancho de la lámina de la caja en cm")
    length: float = Field(gt=0, le=2000, description="Largo de la lámina de la caja en cm")
    flute: str = Field(min_length=1, max_length=10)
    treatment: bool = False
    client: str = Field(min_length=1, max_length=120)
    creases: Crease = Crease()
    inks: Ink = Ink()
    weight: Optional[float] = Field(default=None, ge=0)
    status: BoxStatus = "PENDING"
    type: str = Field(min_length=1, max_length=40)


# pylint: disable=too-many-ancestors
class Box(Document, BoxFields):
    """Caja guardada en MongoDB."""

    symbol: Indexed(str, unique=True)  # type: ignore[valid-type]
    pdf_link: str = ""  # nombre del archivo PDF guardado en el servidor

    class Settings:
        name = "boxes"
        indexes = [
            [("client", pymongo.ASCENDING)],
            [("ect", pymongo.ASCENDING), ("flute", pymongo.ASCENDING)],
        ]

    model_config = ConfigDict(json_schema_extra={
            "example": {
                "symbol": "DEG CR CE-10",
                "ect": 21,
                "liner": "KRAFT",
                "width": 55.8,
                "length": 150.3,
                "flute": "C",
                "treatment": False,
                "client": "DEGASA",
                "creases": {"r1": 10, "r2": 10, "r3": 10},
                "status": "APPROVED",
                "type": "CRR",
            }
        })
