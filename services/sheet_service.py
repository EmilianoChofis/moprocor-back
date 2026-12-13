"""Lógica de negocio de láminas."""

from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Sequence

from beanie import PydanticObjectId
from fastapi import HTTPException

from config.settings import settings
from models.box import Box
from models.program_planning import ProductionRun
from models.sheet import Sheet, SheetFields, SheetFit, SheetSummary, SheetUpdate
from repositories.box_repository import BoxRepository
from scheduling.optimizer import BoxSpec, SheetSpec, single_box_fit
from repositories.sheet_repository import SheetRepository
from utils.query import total_pages


def box_spec(box: Box) -> BoxSpec:
    return BoxSpec(box.symbol, box.width, box.length, box.ect, box.flute, box.liner,
                   bool(box.treatment))


def sheet_spec(sheet: Sheet) -> SheetSpec:
    return SheetSpec(id=str(sheet.id), roll_width=sheet.roll_width, ect=tuple(sheet.ect),
                     speed=sheet.speed, p1=sheet.p1, p2=sheet.p2, p3=sheet.p3,
                     boxes=tuple(sheet.boxes))


class SheetService:
    @staticmethod
    async def get_all_sheets() -> List[Sheet]:
        return await SheetRepository.get_all()

    @staticmethod
    async def get_sheet_by_id(sheet_id: PydanticObjectId) -> Sheet:
        sheet = await SheetRepository.get_by_id(sheet_id)
        if not sheet:
            raise HTTPException(status_code=404, detail="Lámina no encontrada")
        return sheet

    @staticmethod
    async def _check_boxes(symbols: List[str]) -> List[str]:
        unique = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
        found = {b.symbol for b in await BoxRepository.get_by_symbols(unique)}
        missing = [s for s in unique if s not in found]
        if missing:
            raise HTTPException(
                status_code=422, detail=f"No existen las cajas: {', '.join(missing)}"
            )
        return unique

    @staticmethod
    async def create_sheet(data: SheetFields) -> Sheet:
        data.boxes = await SheetService._check_boxes(data.boxes)
        data.ect = sorted(set(data.ect))
        return await SheetRepository.create(Sheet(**data.model_dump()))

    @staticmethod
    async def get_filtered_sheets(
        query: str, page: int, active: Optional[bool] = None
    ) -> List[Sheet]:
        return await SheetRepository.get_filtered(query, page, active)

    @staticmethod
    async def get_pages(query: str, active: Optional[bool] = None) -> int:
        return total_pages(await SheetRepository.count(query, active))

    @staticmethod
    async def get_counts(query: str) -> Dict[str, int]:
        return await SheetRepository.counts(query)

    @staticmethod
    async def fits(roll_width: float, ects: Sequence[int]) -> List[SheetFit]:
        """Cajas (no obsoletas) que caben en un rollo así, con la regla del optimizador."""
        spec = SheetSpec(id="", roll_width=roll_width, ect=tuple(ects), speed=1)
        result = []
        for box in await BoxRepository.get_all():
            if box.status == "OBSOLETE":
                continue
            fit = single_box_fit(spec, box_spec(box))
            if fit:
                outputs, refile = fit
                result.append(SheetFit(
                    symbol=box.symbol, client=box.client, width=box.width, ect=box.ect,
                    outputs=outputs, refile=refile,
                    needs_authorization=refile > settings.max_refile_cm,
                ))
        return sorted(result, key=lambda f: (f.refile, f.symbol))

    @staticmethod
    async def fit_counts() -> Dict[str, int]:
        """Cuántas cajas (no obsoletas) caben en cada rollo, por id de rollo."""
        boxes = [box_spec(b) for b in await BoxRepository.get_all() if b.status != "OBSOLETE"]
        return {
            str(s.id): sum(1 for b in boxes if single_box_fit(sheet_spec(s), b))
            for s in await SheetRepository.get_all()
        }

    @staticmethod
    async def summary(sheet_id: PydanticObjectId, today: Optional[date] = None) -> SheetSummary:
        """Cajas que caben y uso del rollo en la semana actual."""
        sheet = await SheetService.get_sheet_by_id(sheet_id)
        today = today or datetime.now().date()
        monday = datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time())
        runs = await ProductionRun.find({
            "sheet.id": str(sheet.id),
            "scheduled_date": {"$gte": monday, "$lt": monday + timedelta(days=7)},
        }).to_list()
        return SheetSummary(
            fits=await SheetService.fits(sheet.roll_width, sheet.ect),
            week_runs=len({r.run_key for r in runs}),
            week_meters=round(sum(r.linear_meters for r in runs), 1),
        )

    @staticmethod
    async def update_sheet(sheet_id: PydanticObjectId, data: SheetUpdate) -> Sheet:
        sheet = await SheetService.get_sheet_by_id(sheet_id)
        changes = data.model_dump(exclude_unset=True, exclude_none=True)
        if "boxes" in changes:
            changes["boxes"] = await SheetService._check_boxes(changes["boxes"])
        if "ect" in changes:
            changes["ect"] = sorted(set(changes["ect"]))
        for key, value in changes.items():
            setattr(sheet, key, value)
        await sheet.save()
        return sheet

    @staticmethod
    async def change_status(sheet_id: PydanticObjectId) -> Sheet:
        sheet = await SheetService.get_sheet_by_id(sheet_id)
        sheet.status = not sheet.status
        await sheet.save()
        return sheet

    @staticmethod
    async def update_available_meters(sheet_id: PydanticObjectId, meters: int) -> Sheet:
        sheet = await SheetService.get_sheet_by_id(sheet_id)
        sheet.available_meters = meters
        await sheet.save()
        return sheet
