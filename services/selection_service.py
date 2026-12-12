"""Rollos seleccionados (en uso) y cajas comodín."""

from typing import Dict, List, Optional

from beanie import PydanticObjectId
from fastapi import HTTPException

from config.settings import settings
from models.box import Box
from models.selection import BoxWildcardList, SheetsSelection
from models.sheet import Sheet
from repositories.box_repository import BoxRepository
from repositories.selection_repository import BoxWildcardRepository, SheetsSelectionRepository
from repositories.sheet_repository import SheetRepository
from scheduling.optimizer import BoxSpec


def _spec(box: Box) -> BoxSpec:
    return BoxSpec(box.symbol, box.width, box.length, box.ect, box.flute, box.liner,
                   bool(box.treatment))


class SelectionService:
    @staticmethod
    async def get_current_sheet_selection() -> List[Sheet]:
        selection = await SheetsSelectionRepository.get_current_selection()
        if not selection:
            return []
        return await SheetRepository.get_by_ids(selection.sheet_ids)

    @staticmethod
    async def update_sheet_selection(sheet_ids: List[PydanticObjectId]) -> SheetsSelection:
        unique = list(dict.fromkeys(sheet_ids))
        found = {s.id for s in await SheetRepository.get_by_ids(unique)}
        missing = [str(i) for i in unique if i not in found]
        if missing:
            raise HTTPException(status_code=422, detail=f"No existen las láminas: {', '.join(missing)}")
        return await SheetsSelectionRepository.update_selection(SheetsSelection(sheet_ids=unique))

    @staticmethod
    async def get_current_box_wildcards() -> Optional[BoxWildcardList]:
        wildcard_list = await BoxWildcardRepository.get_current_list()
        if not wildcard_list:
            return None
        existing = {b.symbol for b in await BoxRepository.get_by_symbols(wildcard_list.box_symbols)}
        wildcard_list.box_symbols = [s for s in wildcard_list.box_symbols if s in existing]
        return wildcard_list

    @staticmethod
    async def update_box_wildcards(box_symbols: List[str]) -> BoxWildcardList:
        unique = list(dict.fromkeys(box_symbols))
        existing = {b.symbol for b in await BoxRepository.get_by_symbols(unique)}
        missing = [s for s in unique if s not in existing]
        if missing:
            raise HTTPException(status_code=422, detail=f"No existen las cajas: {', '.join(missing)}")
        return await BoxWildcardRepository.update_wildcard_list(unique)

    @staticmethod
    async def filter_by_box_compatibility(symbol: str) -> Dict[str, list]:
        """Comodines que se pueden combinar con la caja y rollos seleccionados que la aceptan."""
        box = await BoxRepository.get_by_symbol(symbol)
        if not box:
            raise HTTPException(status_code=404, detail=f"No existe la caja {symbol}")
        spec = _spec(box)

        wildcards: List[Box] = []
        wildcard_list = await BoxWildcardRepository.get_current_list()
        if wildcard_list:
            candidates = await BoxRepository.get_by_symbols(wildcard_list.box_symbols)
            wildcards = [
                b for b in candidates
                if b.symbol != box.symbol and _spec(b).compatible_with(spec)
            ]

        sheets = [
            s for s in await SelectionService.get_current_sheet_selection()
            if s.status and (
                box.symbol in s.boxes
                or (box.ect in s.ect and box.width + settings.min_refile_cm <= s.roll_width)
            )
        ]
        return {"valid_box_wildcards": wildcards, "valid_sheets": sheets}
