"""Rollos seleccionados (en uso) y cajas comodín."""

import uuid
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from db.tables import UserRow
from models.box import Box
from models.selection import BoxWildcardList, SheetsSelection
from models.sheet import Sheet
from repositories.box_repository import BoxRepository
from repositories.selection_repository import BoxWildcardRepository, SheetsSelectionRepository
from repositories.sheet_repository import SheetRepository
from services import audit
from services.sheet_service import box_spec, sheet_spec, to_schema


class SelectionService:
    @staticmethod
    async def get_current_sheet_selection(db: AsyncSession) -> List[Sheet]:
        ids = await SheetsSelectionRepository.get_ids(db)
        by_id = {s.id: s for s in await SheetRepository.get_by_ids(db, ids)}
        return [to_schema(by_id[i]) for i in ids if i in by_id]

    @staticmethod
    async def update_sheet_selection(
        db: AsyncSession, user: UserRow, sheet_ids: List[uuid.UUID]
    ) -> SheetsSelection:
        unique = list(dict.fromkeys(sheet_ids))
        found = {s.id for s in await SheetRepository.get_by_ids(db, unique)}
        missing = [str(i) for i in unique if i not in found]
        if missing:
            raise HTTPException(status_code=422, detail=f"No existen las láminas: {', '.join(missing)}")
        await SheetsSelectionRepository.replace(db, unique)
        audit.record(db, user, "seleccionar", "rollos", "actual", sheet_ids=unique)
        return SheetsSelection(sheet_ids=unique)

    @staticmethod
    async def get_current_box_wildcards(db: AsyncSession) -> Optional[BoxWildcardList]:
        symbols = await BoxWildcardRepository.get_symbols(db)
        return BoxWildcardList(box_symbols=symbols) if symbols else None

    @staticmethod
    async def update_box_wildcards(
        db: AsyncSession, user: UserRow, box_symbols: List[str]
    ) -> BoxWildcardList:
        unique = list(dict.fromkeys(box_symbols))
        existing = {b.symbol for b in await BoxRepository.get_by_symbols(db, unique)}
        missing = [s for s in unique if s not in existing]
        if missing:
            raise HTTPException(status_code=422, detail=f"No existen las cajas: {', '.join(missing)}")
        await BoxWildcardRepository.replace(db, unique)
        audit.record(db, user, "seleccionar", "comodines", "actual", box_symbols=unique)
        return BoxWildcardList(box_symbols=unique)

    @staticmethod
    async def filter_by_box_compatibility(db: AsyncSession, symbol: str) -> Dict[str, list]:
        """Comodines que se pueden combinar con la caja y rollos activos que la aceptan."""
        box = await BoxRepository.get_by_symbol(db, symbol)
        if not box:
            raise HTTPException(status_code=404, detail=f"No existe la caja {symbol}")
        spec = box_spec(box)

        candidates = await BoxRepository.get_by_symbols(
            db, await BoxWildcardRepository.get_symbols(db)
        )
        wildcards = [
            Box.from_row(b) for b in sorted(candidates, key=lambda b: b.symbol)
            if b.symbol != box.symbol and box_spec(b).compatible_with(spec)
        ]
        # Los mismos rollos y la misma regla que usa el programa: rollos activos que aceptan la caja.
        sheets = [
            to_schema(s) for s in await SheetRepository.get_all(db, active_only=True)
            if sheet_spec(s).accepts(spec)
        ]
        return {"valid_box_wildcards": wildcards, "valid_sheets": sheets}
