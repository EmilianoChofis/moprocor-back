"""Lógica de negocio de cajas."""

from typing import Dict, List, Optional

from beanie import PydanticObjectId
from fastapi import HTTPException, UploadFile
from pymongo.errors import DuplicateKeyError

from models.box import Box, BoxFields, BoxStatus
from models.purchase import Purchase
from models.selection import BoxWildcardList
from models.sheet import Sheet
from repositories.box_repository import BoxRepository
from services import file_storage
from utils.query import total_pages


class BoxService:
    @staticmethod
    async def get_all_boxes() -> List[Box]:
        return await BoxRepository.get_all()

    @staticmethod
    async def get_box_by_symbol(symbol: str) -> Box:
        box = await BoxRepository.get_by_symbol(symbol)
        if not box:
            raise HTTPException(status_code=404, detail=f"No se encontró la caja {symbol}")
        return box

    @staticmethod
    async def create_box(fields: BoxFields, pdf_file: Optional[UploadFile]) -> Box:
        if await BoxRepository.get_by_symbol(fields.symbol):
            raise HTTPException(
                status_code=409, detail=f"Ya existe una caja con el símbolo {fields.symbol}"
            )
        pdf_name = await file_storage.save_pdf(pdf_file) if pdf_file else ""
        box = Box(**fields.model_dump(), pdf_link=pdf_name)
        try:
            return await BoxRepository.create(box)
        except DuplicateKeyError:
            file_storage.delete_pdf(pdf_name)
            raise HTTPException(
                status_code=409, detail=f"Ya existe una caja con el símbolo {fields.symbol}"
            ) from None

    @staticmethod
    async def get_filtered_boxes(
        query: str, page: int, status: Optional[BoxStatus] = None
    ) -> List[Box]:
        return await BoxRepository.get_filtered(query, page, status)

    @staticmethod
    async def get_pages(query: str, status: Optional[BoxStatus] = None) -> int:
        return total_pages(await BoxRepository.count(query, status))

    @staticmethod
    async def get_counts(query: str) -> Dict[str, int]:
        return await BoxRepository.counts(query)

    @staticmethod
    async def get_all_symbols() -> List[str]:
        return await BoxRepository.get_all_symbols()

    @staticmethod
    async def update_box(
        box_id: PydanticObjectId, fields: BoxFields, pdf_file: Optional[UploadFile]
    ) -> Box:
        box = await BoxRepository.get_by_id(box_id)
        if not box:
            raise HTTPException(status_code=404, detail="Caja no encontrada")

        old_symbol = box.symbol
        if fields.symbol != old_symbol and await BoxRepository.get_by_symbol(fields.symbol):
            raise HTTPException(
                status_code=409, detail=f"Ya existe una caja con el símbolo {fields.symbol}"
            )

        old_pdf = box.pdf_link
        if pdf_file:
            box.pdf_link = await file_storage.save_pdf(pdf_file)

        for key, value in fields.model_dump().items():
            setattr(box, key, value)
        await box.save()

        if pdf_file and old_pdf:
            file_storage.delete_pdf(old_pdf)
        if old_symbol != box.symbol:
            await BoxService._rename_references(old_symbol, box.symbol)
        return box

    @staticmethod
    async def _rename_references(old: str, new: str) -> None:
        """Mantiene consistentes los pedidos, láminas y comodines que usan el símbolo."""
        await Purchase.get_motor_collection().update_many(
            {"symbol": old}, {"$set": {"symbol": new}}
        )
        await Sheet.get_motor_collection().update_many(
            {"boxes": old}, {"$set": {"boxes.$[s]": new}}, array_filters=[{"s": old}]
        )
        await BoxWildcardList.get_motor_collection().update_many(
            {"box_symbols": old},
            {"$set": {"box_symbols.$[s]": new}},
            array_filters=[{"s": old}],
        )

    @staticmethod
    async def change_status(symbol: str, status: BoxStatus) -> Box:
        box = await BoxService.get_box_by_symbol(symbol)
        box.status = status
        await box.save()
        return box
