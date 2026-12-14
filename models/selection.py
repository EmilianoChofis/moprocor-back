"""Esquemas de rollos seleccionados y cajas comodín."""

import uuid
from typing import List

from pydantic import BaseModel


class SheetsSelection(BaseModel):
    """Rollos seleccionados para el trabajo actual."""

    sheet_ids: List[uuid.UUID]


class BoxWildcardList(BaseModel):
    """Cajas que se reutilizan seguido para combinar."""

    box_symbols: List[str]
