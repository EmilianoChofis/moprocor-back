"""Guardado seguro de los PDF de las cajas."""

import os
import uuid
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, UploadFile

from config.settings import settings

PDF_MAGIC = b"%PDF-"
_NAME_LENGTH = 36 + len(".pdf")


def _base_dir() -> Path:
    path = Path(settings.files_path).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


async def save_pdf(upload: UploadFile) -> str:
    """Valida y guarda el PDF con un nombre aleatorio. Devuelve el nombre del archivo.

    No se usa el nombre que manda el cliente: así no se puede escribir fuera de la
    carpeta (``../``) ni sobrescribir el PDF de otra caja.
    """
    content = await upload.read(settings.max_pdf_bytes + 1)
    if len(content) > settings.max_pdf_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"El PDF no puede pesar más de {settings.max_pdf_bytes // (1024 * 1024)} MB",
        )
    if not content.startswith(PDF_MAGIC):
        raise HTTPException(status_code=400, detail="El archivo debe ser un PDF")

    name = f"{uuid.uuid4()}.pdf"
    (_base_dir() / name).write_bytes(content)
    return name


def resolve_pdf(name: str) -> Optional[Path]:
    """Ruta del PDF si el nombre es válido y el archivo existe; si no, ``None``."""
    if not name or len(name) > _NAME_LENGTH or not name.endswith(".pdf"):
        return None
    base = _base_dir()
    path = (base / name).resolve()
    if path.parent != base or not path.is_file():
        return None
    return path


def delete_pdf(name: str) -> None:
    path = resolve_pdf(name)
    if path is not None:
        try:
            os.remove(path)
        except OSError:
            pass
