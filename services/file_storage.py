"""PDF de las cajas, guardados en la base de datos.

Así entran en los respaldos de PostgreSQL y funcionan igual con uno o varios
servidores (no dependen del disco de una máquina).
"""

import uuid
from typing import Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import settings
from db.tables import BoxFileRow

PDF_MAGIC = b"%PDF-"


async def read_pdf(upload: UploadFile) -> bytes:
    """Lee y valida el PDF subido (tamaño máximo y que de verdad sea PDF)."""
    content = await upload.read(settings.max_pdf_bytes + 1)
    if len(content) > settings.max_pdf_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"El PDF no puede pesar más de {settings.max_pdf_bytes // (1024 * 1024)} MB",
        )
    if not content.startswith(PDF_MAGIC):
        raise HTTPException(status_code=400, detail="El archivo debe ser un PDF")
    return content


async def store_pdf(db: AsyncSession, box_id: uuid.UUID, content: bytes) -> str:
    """Guarda (o reemplaza) el PDF de la caja. Devuelve su nombre público.

    No se usa el nombre que manda el cliente: se genera uno aleatorio.
    """
    name = f"{uuid.uuid4()}.pdf"
    row = await db.get(BoxFileRow, box_id)
    if row is None:
        db.add(BoxFileRow(box_id=box_id, name=name, content=content, size=len(content)))
    else:
        row.name, row.content, row.size = name, content, len(content)
    return name


async def get_pdf(db: AsyncSession, box_id: uuid.UUID) -> Optional[BoxFileRow]:
    return await db.get(BoxFileRow, box_id)
