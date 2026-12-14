"""Rutas de cajas: /v1/boxes."""

import uuid
from typing import Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, ValidationError

from api.deps import Editor
from api.routes.params import PAGE, PAGE_SIZE, SEARCH
from config.database import Session
from models.box import Box, BoxFields, BoxStatus
from models.common import Page
from models.sheet import Sheet
from repositories.box_repository import BoxRepository
from services import file_storage
from services.box_service import BoxService
from services.selection_service import SelectionService

router = APIRouter()

SYMBOL = Query(min_length=1, max_length=120)


class StatusChange(BaseModel):
    status: BoxStatus


class Compatibility(BaseModel):
    """Con qué se puede combinar una caja y en qué rollos activos se puede correr."""

    valid_box_wildcards: List[Box]
    valid_sheets: List[Sheet]


def _fields_from_form(
    symbol: str, ect: int, liner: str, width: float, length: float, flute: str,
    treatment: bool, client: str, crease1: Optional[float], crease2: Optional[float],
    crease3: Optional[float], gcmi_1: str, gcmi_2: str, gcmi_3: str, gcmi_4: str,
    weight: Optional[float], box_status: str, box_type: str,
) -> BoxFields:
    try:
        return BoxFields(
            symbol=symbol.strip(),
            ect=ect,
            liner=liner.strip(),
            width=width,
            length=length,
            flute=flute.strip(),
            treatment=treatment,
            client=client.strip(),
            creases={"r1": crease1, "r2": crease2, "r3": crease3},
            inks={"gcmi_1": gcmi_1 or None, "gcmi_2": gcmi_2 or None,
                  "gcmi_3": gcmi_3 or None, "gcmi_4": gcmi_4 or None},
            weight=weight,
            status=box_status,
            type=box_type.strip(),
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(include_url=False, include_context=False),
        ) from None


async def _pdf(upload: Optional[UploadFile]) -> Optional[bytes]:
    if upload is None or not upload.filename:
        return None
    return await file_storage.read_pdf(upload)


# ------------------------------------------------------------------ consultas


@router.get("", response_model=Page[Box])
async def list_boxes(
    db: Session,
    q: str = SEARCH,
    page: int = PAGE,
    page_size: int = PAGE_SIZE,
    box_status: Optional[BoxStatus] = Query(None, alias="status"),
):
    """Cajas por símbolo, con búsqueda (símbolo, cliente, liner, flauta, tipo, ECT) y estado."""
    return await BoxService.list_boxes(db, q, page, page_size, box_status)


@router.get("/counts", response_model=Dict[str, int])
async def counts(db: Session, q: str = SEARCH):
    """Cajas por estado (APPROVED, PENDING, OBSOLETE) y en total (todas)."""
    return await BoxService.get_counts(db, q)


@router.get("/symbols", response_model=List[str])
async def symbols(db: Session):
    return await BoxService.get_all_symbols(db)


@router.get("/lookup", response_model=Box)
async def lookup(db: Session, symbol: str = SYMBOL):
    """Caja por su símbolo."""
    return await BoxService.get_box_by_symbol(db, symbol)


@router.get("/compatibility", response_model=Compatibility)
async def compatibility(db: Session, symbol: str = SYMBOL):
    """Comodines compatibles con la caja y rollos activos que la aceptan."""
    return await SelectionService.filter_by_box_compatibility(db, symbol)


@router.get("/{box_id}", response_model=Box)
async def get_box(db: Session, box_id: uuid.UUID):
    return await BoxService.get_box(db, box_id)


@router.get("/{box_id}/pdf")
async def get_box_pdf(db: Session, box_id: uuid.UUID):
    box = await BoxRepository.get_by_id(db, box_id)
    pdf = await file_storage.get_pdf(db, box_id) if box else None
    if pdf is None:
        raise HTTPException(status_code=404, detail="PDF no encontrado")
    safe_name = "".join(c if c.isalnum() or c in " -_." else "_" for c in box.symbol)
    return Response(
        content=pdf.content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe_name}.pdf"'},
    )


# ------------------------------------------------------------------ cambios


@router.post("", response_model=Box, status_code=status.HTTP_201_CREATED)
async def create_box(
    db: Session,
    user: Editor,
    symbol: str = Form(...),
    ect: int = Form(...),
    liner: str = Form(...),
    width: float = Form(...),
    length: float = Form(...),
    flute: str = Form(...),
    treatment: bool = Form(False),
    client: str = Form(...),
    crease1: Optional[float] = Form(None),
    crease2: Optional[float] = Form(None),
    crease3: Optional[float] = Form(None),
    gcmi_1: str = Form(""),
    gcmi_2: str = Form(""),
    gcmi_3: str = Form(""),
    gcmi_4: str = Form(""),
    weight: Optional[float] = Form(None),
    box_status: BoxStatus = Form("PENDING"),
    box_type: str = Form(...),
    file: Optional[UploadFile] = File(None),
):
    """Alta de caja (formulario multipart, con PDF opcional en ``file``)."""
    fields = _fields_from_form(
        symbol, ect, liner, width, length, flute, treatment, client, crease1, crease2,
        crease3, gcmi_1, gcmi_2, gcmi_3, gcmi_4, weight, box_status, box_type,
    )
    return await BoxService.create_box(db, user, fields, await _pdf(file))


@router.put("/{box_id}", response_model=Box)
async def update_box(
    db: Session,
    user: Editor,
    box_id: uuid.UUID,
    symbol: str = Form(...),
    ect: int = Form(...),
    liner: str = Form(...),
    width: float = Form(...),
    length: float = Form(...),
    flute: str = Form(...),
    treatment: bool = Form(False),
    client: str = Form(...),
    crease1: Optional[float] = Form(None),
    crease2: Optional[float] = Form(None),
    crease3: Optional[float] = Form(None),
    gcmi_1: str = Form(""),
    gcmi_2: str = Form(""),
    gcmi_3: str = Form(""),
    gcmi_4: str = Form(""),
    weight: Optional[float] = Form(None),
    box_status: BoxStatus = Form("PENDING"),
    box_type: str = Form(...),
    file: Optional[UploadFile] = File(None),
):
    """Edición completa de la caja. Si cambia el símbolo, se propaga a pedidos y láminas."""
    fields = _fields_from_form(
        symbol, ect, liner, width, length, flute, treatment, client, crease1, crease2,
        crease3, gcmi_1, gcmi_2, gcmi_3, gcmi_4, weight, box_status, box_type,
    )
    return await BoxService.update_box(db, user, box_id, fields, await _pdf(file))


@router.patch("/{box_id}/status", response_model=Box)
async def change_status(db: Session, user: Editor, box_id: uuid.UUID, data: StatusChange):
    return await BoxService.change_status(db, user, box_id, data.status)
