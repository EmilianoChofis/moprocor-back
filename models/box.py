"""Esquemas de caja (diseño/ficha técnica)."""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from models.common import Identified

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

    def columns(self) -> dict:
        """Los campos como columnas de la tabla ``boxes``."""
        data = self.model_dump(exclude={"creases", "inks"})
        data.update(
            crease_r1=self.creases.r1, crease_r2=self.creases.r2, crease_r3=self.creases.r3,
            **self.inks.model_dump(),
        )
        return data


class Box(Identified, BoxFields):
    """Caja tal como la devuelve la API."""

    pdf_link: str = ""  # nombre del PDF guardado; se descarga en /v1/boxes/{id}/pdf

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "id": "0b6f3c1e-2f0a-4a59-9a2b-4c6c1c2f1a10",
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

    @classmethod
    def from_row(cls, row) -> "Box":
        return cls(
            id=row.id, symbol=row.symbol, ect=row.ect, liner=row.liner, width=row.width,
            length=row.length, flute=row.flute, treatment=row.treatment, client=row.client,
            creases=Crease(r1=row.crease_r1, r2=row.crease_r2, r3=row.crease_r3),
            inks=Ink(gcmi_1=row.gcmi_1, gcmi_2=row.gcmi_2, gcmi_3=row.gcmi_3,
                     gcmi_4=row.gcmi_4),
            weight=row.weight, status=row.status, type=row.type, pdf_link=row.pdf_link,
        )
