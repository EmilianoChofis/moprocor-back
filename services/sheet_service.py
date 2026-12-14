"""Lógica de negocio de láminas."""

import uuid
from datetime import timedelta
from typing import Dict, List, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import settings
from db.tables import BoxRow, RunRow, SheetBoxRow, SheetRow, UserRow
from models.sheet import Sheet, SheetFields, SheetFit, SheetSummary, SheetUpdate
from repositories.box_repository import BoxRepository
from repositories.sheet_repository import SheetRepository
from scheduling.optimizer import BoxSpec, SheetSpec, single_box_fit
from services import audit
from utils import timez
from utils.query import total_pages


def box_spec(box: BoxRow) -> BoxSpec:
    return BoxSpec(box.symbol, box.width, box.length, box.ect, box.flute, box.liner,
                   bool(box.treatment))


def sheet_spec(sheet: SheetRow) -> SheetSpec:
    return SheetSpec(id=str(sheet.id), roll_width=sheet.roll_width, ect=tuple(sheet.ect),
                     speed=sheet.speed, p1=sheet.p1, p2=sheet.p2, p3=sheet.p3,
                     boxes=tuple(sheet.boxes))


def to_schema(sheet: SheetRow) -> Sheet:
    return Sheet(
        id=sheet.id, roll_width=sheet.roll_width, p1=sheet.p1, p2=sheet.p2, p3=sheet.p3,
        ect=list(sheet.ect), grams=sheet.grams, description=sheet.description,
        boxes=sheet.boxes, speed=sheet.speed, status=sheet.status,
        available_meters=sheet.available_meters,
    )


def _links(symbols: List[str]) -> List[SheetBoxRow]:
    return [SheetBoxRow(box_symbol=s, position=n) for n, s in enumerate(symbols)]


class SheetService:
    @staticmethod
    async def get_all_sheets(db: AsyncSession) -> List[Sheet]:
        return [to_schema(s) for s in await SheetRepository.get_all(db)]

    @staticmethod
    async def _get(db: AsyncSession, sheet_id: uuid.UUID) -> SheetRow:
        sheet = await SheetRepository.get_by_id(db, sheet_id)
        if not sheet:
            raise HTTPException(status_code=404, detail="Lámina no encontrada")
        return sheet

    @staticmethod
    async def get_sheet_by_id(db: AsyncSession, sheet_id: uuid.UUID) -> Sheet:
        return to_schema(await SheetService._get(db, sheet_id))

    @staticmethod
    async def _check_boxes(db: AsyncSession, symbols: List[str]) -> List[str]:
        unique = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
        found = {b.symbol for b in await BoxRepository.get_by_symbols(db, unique)}
        missing = [s for s in unique if s not in found]
        if missing:
            raise HTTPException(
                status_code=422, detail=f"No existen las cajas: {', '.join(missing)}"
            )
        return unique

    @staticmethod
    async def create_sheet(db: AsyncSession, user: UserRow, data: SheetFields) -> Sheet:
        boxes = await SheetService._check_boxes(db, data.boxes)
        sheet = SheetRow(
            **data.model_dump(exclude={"boxes", "ect", "description"}),
            ect=sorted(set(data.ect)), description=data.description or "",
            box_links=_links(boxes),
        )
        db.add(sheet)
        await db.flush()
        audit.record(db, user, "crear", "lamina", sheet.id, roll_width=sheet.roll_width)
        return to_schema(sheet)

    @staticmethod
    async def get_filtered_sheets(
        db: AsyncSession, query: str, page: int, active: Optional[bool] = None
    ) -> List[Sheet]:
        return [to_schema(s) for s in await SheetRepository.get_filtered(db, query, page, active)]

    @staticmethod
    async def get_pages(db: AsyncSession, query: str, active: Optional[bool] = None) -> int:
        return total_pages(await SheetRepository.count(db, query, active))

    @staticmethod
    async def get_counts(db: AsyncSession, query: str) -> Dict[str, int]:
        return await SheetRepository.counts(db, query)

    @staticmethod
    async def fits(db: AsyncSession, roll_width: float, ects: Sequence[int]) -> List[SheetFit]:
        """Cajas (no obsoletas) que caben en un rollo así, con la regla del optimizador."""
        spec = SheetSpec(id="", roll_width=roll_width, ect=tuple(ects), speed=1)
        # Solo se traen de la base las cajas con un ECT que el rollo fabrica y que caben.
        stmt = select(BoxRow).where(
            BoxRow.status != "OBSOLETE",
            BoxRow.ect.in_(list(ects)),
            BoxRow.width + settings.min_refile_cm <= roll_width,
        )
        result = []
        for box in (await db.scalars(stmt)).all():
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
    async def fit_counts(db: AsyncSession) -> Dict[str, int]:
        """Cuántas cajas (no obsoletas) caben en cada rollo, por id de rollo."""
        stmt = select(BoxRow).where(BoxRow.status != "OBSOLETE")
        boxes = [box_spec(b) for b in (await db.scalars(stmt)).all()]
        return {
            str(s.id): sum(1 for b in boxes if single_box_fit(sheet_spec(s), b))
            for s in await SheetRepository.get_all(db)
        }

    @staticmethod
    async def summary(db: AsyncSession, sheet_id: uuid.UUID) -> SheetSummary:
        """Cajas que caben y uso del rollo en la semana actual (local)."""
        sheet = await SheetService._get(db, sheet_id)
        today = timez.today()
        monday = today - timedelta(days=today.weekday())
        stmt = select(
            func.count(func.distinct(RunRow.run_key)),
            func.coalesce(func.sum(RunRow.linear_meters), 0),
        ).where(
            RunRow.sheet_id == sheet.id,
            RunRow.scheduled_date >= monday,
            RunRow.scheduled_date < monday + timedelta(days=7),
        )
        runs, meters = (await db.execute(stmt)).one()
        return SheetSummary(
            fits=await SheetService.fits(db, sheet.roll_width, sheet.ect),
            week_runs=runs,
            week_meters=round(float(meters), 1),
        )

    @staticmethod
    async def update_sheet(
        db: AsyncSession, user: UserRow, sheet_id: uuid.UUID, data: SheetUpdate
    ) -> Sheet:
        sheet = await SheetService._get(db, sheet_id)
        changes = data.model_dump(exclude_unset=True, exclude_none=True)
        if "boxes" in changes:
            boxes = await SheetService._check_boxes(db, changes.pop("boxes"))
            if boxes != sheet.boxes:
                sheet.box_links.clear()
                await db.flush()
                sheet.box_links.extend(_links(boxes))
                changes["boxes"] = boxes
        if "ect" in changes:
            changes["ect"] = sorted(set(changes["ect"]))
        for key, value in changes.items():
            if key != "boxes":
                setattr(sheet, key, value)
        await db.flush()
        audit.record(db, user, "editar", "lamina", sheet.id, changes=sorted(changes))
        return to_schema(sheet)

    @staticmethod
    async def change_status(db: AsyncSession, user: UserRow, sheet_id: uuid.UUID) -> Sheet:
        sheet = await SheetService._get(db, sheet_id)
        sheet.status = not sheet.status
        audit.record(db, user, "cambiar_estado", "lamina", sheet.id, active=sheet.status)
        return to_schema(sheet)

    @staticmethod
    async def update_available_meters(
        db: AsyncSession, user: UserRow, sheet_id: uuid.UUID, meters: int
    ) -> Sheet:
        sheet = await SheetService._get(db, sheet_id)
        previous, sheet.available_meters = sheet.available_meters, meters
        audit.record(db, user, "metros_disponibles", "lamina", sheet.id,
                     before=previous, after=meters)
        return to_schema(sheet)
