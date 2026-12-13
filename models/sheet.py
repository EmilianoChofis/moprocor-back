"""Modelo de lámina / rollo de la corrugadora."""

from typing import List, Optional

import pymongo
from beanie import Document
from pydantic import ConfigDict, BaseModel, Field


class SheetFields(BaseModel):
    """Campos editables de una lámina."""

    roll_width: int = Field(gt=0, le=400, description="Ancho del rollo en cm")
    p1: int = Field(ge=0)
    p2: int = Field(ge=0)
    p3: int = Field(ge=0)
    ect: List[int] = Field(min_length=1)
    grams: float = Field(ge=0)
    description: Optional[str] = Field(default="", max_length=500)
    boxes: List[str] = Field(default_factory=list, description="Símbolos de cajas asociadas")
    speed: int = Field(gt=0, le=1000, description="Velocidad en m/min")
    status: bool = True
    available_meters: int = Field(default=0, ge=0)


class SheetUpdate(BaseModel):
    """Actualización parcial de una lámina: solo se aplican los campos enviados."""

    roll_width: Optional[int] = Field(default=None, gt=0, le=400)
    p1: Optional[int] = Field(default=None, ge=0)
    p2: Optional[int] = Field(default=None, ge=0)
    p3: Optional[int] = Field(default=None, ge=0)
    ect: Optional[List[int]] = Field(default=None, min_length=1)
    grams: Optional[float] = Field(default=None, ge=0)
    description: Optional[str] = Field(default=None, max_length=500)
    boxes: Optional[List[str]] = None
    speed: Optional[int] = Field(default=None, gt=0, le=1000)
    status: Optional[bool] = None
    available_meters: Optional[int] = Field(default=None, ge=0)


class Sheet(Document, SheetFields):
    """Lámina guardada en MongoDB."""

    class Settings:
        name = "sheets"
        indexes = [
            [("status", pymongo.ASCENDING)],
            [("roll_width", pymongo.ASCENDING)],
        ]

    model_config = ConfigDict(json_schema_extra={
            "example": {
                "roll_width": 133,
                "p1": 110,
                "p2": 110,
                "p3": 110,
                "ect": [19, 21],
                "grams": 389,
                "description": "Kraft 133",
                "boxes": ["DEG CR CE-10"],
                "speed": 80,
                "status": True,
                "available_meters": 0,
            }
        })


class SheetFit(BaseModel):
    """Cómo se aprovecha un rollo con una caja que va sola."""

    symbol: str
    client: str
    width: float
    ect: int
    outputs: int
    refile: float
    needs_authorization: bool


class SheetSummary(BaseModel):
    """Lo que se muestra en la ficha de un rollo."""

    fits: List[SheetFit]
    week_runs: int
    week_meters: float
