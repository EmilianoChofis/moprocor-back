"""Consultas de rollos seleccionados y cajas comodín (un solo documento de cada uno)."""

from typing import List, Optional

from models.selection import BoxWildcardList, SheetsSelection


class SheetsSelectionRepository:
    @staticmethod
    async def get_current_selection() -> Optional[SheetsSelection]:
        return await SheetsSelection.find_one()

    @staticmethod
    async def update_selection(selection: SheetsSelection) -> SheetsSelection:
        current = await SheetsSelection.find_one()
        if current:
            current.sheet_ids = selection.sheet_ids
            await current.save()
            return current
        return await selection.insert()


class BoxWildcardRepository:
    @staticmethod
    async def get_current_list() -> Optional[BoxWildcardList]:
        return await BoxWildcardList.find_one()

    @staticmethod
    async def update_wildcard_list(box_symbols: List[str]) -> BoxWildcardList:
        current = await BoxWildcardList.find_one()
        if current:
            current.box_symbols = box_symbols
            await current.save()
            return current
        return await BoxWildcardList(box_symbols=box_symbols).insert()
