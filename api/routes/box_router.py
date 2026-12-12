"""Rutas de cajas."""

from typing import Dict, List, Optional

from beanie import PydanticObjectId
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import ValidationError

from api.deps import CanEdit
from models.box import Box, BoxFields, BoxStatus
from services import file_storage
from services.box_service import BoxService

router = APIRouter()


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


@router.get("/getAll", response_model=List[Box])
async def get_boxes():
    return await BoxService.get_all_boxes()


@router.get("/getBySymbol/{symbol:path}", response_model=Box)
async def get_box_by_symbol(symbol: str):
    return await BoxService.get_box_by_symbol(symbol)


@router.get("/getFilteredBoxes", response_model=List[Box])
async def get_filtered_boxes(
    query: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    box_status: Optional[BoxStatus] = Query(None, alias="status"),
):
    return await BoxService.get_filtered_boxes(query, page, box_status)


@router.get("/getPages", response_model=int)
async def get_pages(
    query: str = Query("", max_length=100),
    box_status: Optional[BoxStatus] = Query(None, alias="status"),
):
    return await BoxService.get_pages(query, box_status)


@router.get("/getCounts", response_model=Dict[str, int])
async def get_counts(query: str = Query("", max_length=100)):
    """Cajas por estado (APPROVED, PENDING, OBSOLETE) y en total (todas)."""
    return await BoxService.get_counts(query)


@router.get("/getSymbols", response_model=List[str])
async def get_symbols():
    return await BoxService.get_all_symbols()


@router.get("/pdf/{box_id}")
async def get_box_pdf(box_id: PydanticObjectId):
    box = await Box.get(box_id)
    path = file_storage.resolve_pdf(box.pdf_link) if box else None
    if path is None:
        raise HTTPException(status_code=404, detail="PDF no encontrado")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=f"{box.symbol}.pdf",
        content_disposition_type="inline",
    )


@router.post(
    "/create", response_model=Box, status_code=status.HTTP_201_CREATED, dependencies=[CanEdit]
)
async def create_box(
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
    fields = _fields_from_form(
        symbol, ect, liner, width, length, flute, treatment, client, crease1, crease2,
        crease3, gcmi_1, gcmi_2, gcmi_3, gcmi_4, weight, box_status, box_type,
    )
    return await BoxService.create_box(fields, file if file and file.filename else None)


@router.put("/update/{box_id}", response_model=Box, dependencies=[CanEdit])
async def update_box(
    box_id: PydanticObjectId,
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
    pdf_file: Optional[UploadFile] = File(None),
):
    fields = _fields_from_form(
        symbol, ect, liner, width, length, flute, treatment, client, crease1, crease2,
        crease3, gcmi_1, gcmi_2, gcmi_3, gcmi_4, weight, box_status, box_type,
    )
    return await BoxService.update_box(
        box_id, fields, pdf_file if pdf_file and pdf_file.filename else None
    )


@router.patch("/changeStatus/{symbol:path}", response_model=Box, dependencies=[CanEdit])
async def change_status(symbol: str, box_status: BoxStatus):
    return await BoxService.change_status(symbol, box_status)
